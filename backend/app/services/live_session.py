"""Who a live stream belongs to, and whether it may stay open.

The stream route used to depend on `current_user`, which takes `get_db`; a yield
dependency's teardown runs only after the response ends, so every open stream held
a pooled connection (and sat "idle in transaction" on PostgreSQL for hours). Here
the stream is authenticated once, in a short session that is closed before the
response starts, and every later check borrows a connection for milliseconds.

Revocation rule (spec section 5, `GET /api/live`). A stream stays open only while
ALL of these hold: the token is not past its own `exp`; the user exists, is active
and is not the system user; and the sign-in it belongs to (the session FAMILY) still
has a live head, with no explicit revoke since the stream connected.

Rotation alone never ends a stream: it inserts the successor in the same commit
that stamps the old row (`revoked_at` AND `rotated_at`). An explicit revoke leaves
`rotated_at` NULL: logout, logout-all, password change, admin disable or revoke,
the user's own device revoke, refresh-reuse detection. Two shapes need two checks:

- the head check: no live row left in the family (logout-all, password change,
  disable, reuse detection revoke every row);
- the explicit-revoke check: ANY row of the family revoked without rotation since
  connect. This covers the refresh grace path (Checker v2 S1): a lost refresh
  response lets the old token be presented again within 60 s, which mints a second
  successor; the first successor is never revoked, so a later single logout or
  device revoke stamps only the newest row and leaves a live head behind.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.api.deps import resolve_session_user
from app.db import db_session
from app.models.user import Session as UserSession, User, UserRole


@dataclass(frozen=True)
class StreamIdentity:
    """Plain values copied out of the connect-time session. Nothing here is an
    ORM object, so the stream generator never touches a database session."""

    user_id: uuid.UUID
    role: str
    session_id: uuid.UUID
    family_id: uuid.UUID
    exp: Optional[int]
    connected_at: datetime


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def authenticate_stream(token: str) -> StreamIdentity:
    """The same checks as `current_user` (one shared `resolve_session_user`), in a
    session that is closed before this returns. Raises HTTPException(401)."""
    # Stamp the connect time BEFORE the session check: a revoke that commits between
    # the two is then later than `connected_at`, so the explicit-revoke check sees it.
    connected_at = datetime.now(timezone.utc)
    with db_session() as db:
        resolved = resolve_session_user(db, token, use_cache=False)
        user = resolved.user
        if user.role == UserRole.system:
            raise HTTPException(status_code=401, detail="inactive_or_unknown_user")
        row = db.get(UserSession, resolved.session_id)
        family = (row.family_id or row.id) if row is not None else resolved.session_id
        return StreamIdentity(
            user_id=user.id,
            role=getattr(user.role, "value", str(user.role)),
            session_id=resolved.session_id,
            family_id=family,
            exp=resolved.exp,
            connected_at=connected_at,
        )


def recheck_stream(
    ident: StreamIdentity, *, now: Optional[datetime] = None,
) -> Optional[str]:
    """Why this stream must close, or None. Reads the database directly (never
    the 10 s session cache) in its own short session. Runs in a worker thread."""
    now = now or datetime.now(timezone.utc)
    with db_session() as db:
        user = db.get(User, ident.user_id)
        if user is None or not user.is_active or user.role == UserRole.system:
            return "user_inactive"
        rows = db.scalars(
            select(UserSession).where(
                UserSession.user_id == ident.user_id,
                or_(UserSession.family_id == ident.family_id,
                    UserSession.id == ident.family_id),
            )
        ).all()
        has_head = False
        for row in rows:
            revoked = _utc(row.revoked_at)
            if revoked is None:
                if _utc(row.expires_at) > now:
                    has_head = True
            elif row.rotated_at is None and revoked > ident.connected_at:
                return "session_ended"  # an explicit revoke of any row of the family
        if not has_head:
            return "session_ended"
    return None


def make_check(ident: StreamIdentity) -> Callable[[], Optional[str]]:
    return lambda: recheck_stream(ident)
