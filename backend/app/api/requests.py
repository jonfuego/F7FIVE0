"""Media request flow: search upstream, request, admin approve/deny.

Users search Radarr/Sonarr's lookup, file a request, and watch its status.
Admins approve (which adds the item to Radarr or Sonarr) or deny. The sync
job flips approved requests to `available` when the item lands in the
library (see services/sync.py _resolve_requests). No download is ever
exposed to a user; this only files acquisition with the *arr stack.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_db, require_admin
from app.api.schemas import (
    NotificationListOut, NotificationOut, NotificationsRead, RequestCreate,
    RequestDeny, RequestOut, RequestSearchResultOut,
)
from app.models.notification import REQUEST_KINDS, Notification
from app.services import request_notifications as notifications
from app.services import arr_settings
from app.models.movie import Movie
from app.models.request import (
    KIND_MOVIE, KIND_SERIES, Request, STATUS_APPROVED, STATUS_AVAILABLE,
    STATUS_DENIED, STATUS_PENDING,
)
from app.models.tv import Series
from app.models.user import User, UserRole
from app.services.arr._base import ArrAuthError, ArrClientError, ArrUnreachableError
from app.services.arr.radarr import RadarrClient
from app.services.arr.sonarr import SonarrClient
from app.services.poster_url import trusted_poster_url


router = APIRouter()

# Approved this long ago and still not in the library: shown as "stuck".
STUCK_AFTER = timedelta(days=3)

# The *arr add (lookup, then add) gets this many seconds in all, however slowly the app
# answers; it runs while the request row is claimed, so a stall would hold the claim.
ADD_TOTAL_TIMEOUT = 30.0
# A second admin waits at most this long for that claim before getting 409 request_busy.
CLAIM_LOCK_WAIT = 2.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def requests_enabled(kind: str) -> bool:
    """Requests need the matching *arr: Radarr for movies, Sonarr for series."""
    if kind == KIND_MOVIE:
        return arr_settings.configured("radarr")
    if kind == KIND_SERIES:
        return arr_settings.configured("sonarr")
    return False


def _require_enabled(kind: str) -> None:
    if not requests_enabled(kind):
        raise HTTPException(status_code=409, detail="requests_disabled")


def _poster_from_images(images: Optional[list], cover_type: str = "poster") -> Optional[str]:
    for img in images or []:
        if (img or {}).get("coverType") == cover_type:
            url = img.get("remoteUrl") or img.get("url")
            if url:
                return url
    for img in images or []:
        url = (img or {}).get("remoteUrl") or (img or {}).get("url")
        if url:
            return url
    return None


def _open_request_ids(db: Session, kind: str) -> set[str]:
    """external_ids of this kind that already have a non-denied request."""
    rows = db.scalars(
        select(Request.external_id).where(
            Request.kind == kind,
            Request.status != STATUS_DENIED,
        )
    ).all()
    return set(rows)


def is_stuck(req: Request, now: Optional[datetime] = None) -> bool:
    """Approved for more than STUCK_AFTER and not available yet."""
    if req.status != STATUS_APPROVED or req.approved_at is None:
        return False
    since = req.approved_at
    if since.tzinfo is None:  # SQLite hands back naive UTC
        since = since.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - since > STUCK_AFTER


def _to_out(req: Request, *, requested_by: Optional[str] = None) -> RequestOut:
    out = RequestOut.model_validate(req)
    out.requested_by = requested_by
    out.stuck = is_stuck(req)
    out.poster_url = trusted_poster_url(out.poster_url)   # never a raw member-supplied URL
    return out


def _prepare_add(req: Request) -> Callable[[], None]:
    """Read the saved quality profile, root folder and credentials, and return the call that
    adds the requested title to Radarr or Sonarr. An unset pair is a 422 (HTTPException) so
    a misconfigured deploy fails loudly; the call raises ArrClientError on an *arr error.
    Settings are read here, before the request row is claimed, so the claim's transaction
    does nothing but the claim until the network call.

    A refused add for a title the *arr already holds is success: an earlier add may have
    gone through while saving the approval failed, or an admin added it by hand."""
    app_name = "radarr" if req.kind == KIND_MOVIE else "sonarr"
    profile = arr_settings.quality_profile_id(app_name)
    root = arr_settings.root_folder(app_name)
    if not profile or not root:
        raise HTTPException(
            status_code=422,
            detail=f"{app_name}_quality_profile_id / {app_name}_root_folder not configured",
        )
    creds = arr_settings.creds(app_name)
    external_id = int(req.external_id)

    def add() -> None:
        if req.kind == KIND_MOVIE:
            with RadarrClient(*creds, total_timeout=ADD_TOTAL_TIMEOUT) as rc:
                try:
                    rc.add_movie(external_id, profile, root)
                except (ArrAuthError, ArrUnreachableError):
                    raise
                except ArrClientError:
                    if rc.find_movie(external_id) is None:
                        raise
        else:
            with SonarrClient(*creds, total_timeout=ADD_TOTAL_TIMEOUT) as sc:
                try:
                    sc.add_series(external_id, profile, root)
                except (ArrAuthError, ArrUnreachableError):
                    raise
                except ArrClientError:
                    if sc.find_series(external_id) is None:
                        raise

    return add


def _lock_error(exc: OperationalError) -> bool:
    """True when `exc` is the database refusing to wait longer for a row lock."""
    orig = exc.orig
    if getattr(orig, "sqlstate", None) == "55P03" or getattr(orig, "pgcode", None) == "55P03":
        return True                                   # PostgreSQL lock_not_available
    return "database is locked" in str(orig).lower()   # SQLite busy


def _claim_pending(db: Session, request_id: uuid.UUID, **values) -> None:
    """Move a request out of pending with one conditional UPDATE. Of two callers racing on
    the same row only one matches `status = 'pending'`: the other waits on the row lock
    until the winner commits (PostgreSQL re-checks the condition) or rolls back, then
    matches nothing and gets a 409 naming the status it found. The row stays locked in
    this transaction until the caller commits, so the winner's *arr call and
    notification happen with the loser held out, never alongside it. The wait is short
    (CLAIM_LOCK_WAIT): a caller that cannot get the lock in time gets 409 request_busy."""
    dialect = db.get_bind().dialect.name
    previous_busy = None
    if dialect == "postgresql":
        db.execute(text(f"SET LOCAL lock_timeout = {int(CLAIM_LOCK_WAIT * 1000)}"))
    elif dialect == "sqlite":
        previous_busy = db.execute(text("PRAGMA busy_timeout")).scalar()
        db.execute(text(f"PRAGMA busy_timeout = {int(CLAIM_LOCK_WAIT * 1000)}"))
    try:
        claimed = db.execute(
            update(Request)
            .where(Request.id == request_id, Request.status == STATUS_PENDING)
            .values(**values)
            .execution_options(synchronize_session=False)
        ).rowcount
    except OperationalError as exc:
        db.rollback()
        if _lock_error(exc):
            raise HTTPException(status_code=409, detail="request_busy")
        raise
    finally:
        if previous_busy is not None:
            db.execute(text(f"PRAGMA busy_timeout = {int(previous_busy)}"))
    if dialect == "postgresql" and claimed == 1:
        db.execute(text("SET LOCAL lock_timeout = 0"))   # the rest of the transaction waits as before
    if claimed == 1:
        return
    db.rollback()
    current = db.scalar(select(Request.status).where(Request.id == request_id))
    if current is None:
        raise HTTPException(status_code=404, detail="request_not_found")
    raise HTTPException(status_code=409, detail=f"request_not_pending: {current}")


def _approve_in_arr(db: Session, req: Request) -> None:
    """Claim the pending row, add to the *arr, then commit. Only the claim's winner
    reaches the *arr. On any failure the claim is rolled back and the request stays
    pending (the 422 / 502 propagates with nothing written)."""
    add = _prepare_add(req)
    _claim_pending(
        db, req.id, status=STATUS_APPROVED, approved_at=datetime.now(timezone.utc),
    )
    try:
        add()
    except ArrClientError:
        db.rollback()
        raise HTTPException(status_code=502, detail="arr_add_failed")
    except BaseException:
        db.rollback()
        raise
    db.commit()
    db.refresh(req)


# ---------------------------------------------------------------------------
# Search (any user)
# ---------------------------------------------------------------------------
@router.get("/search", response_model=list[RequestSearchResultOut])
def search_upstream(
    _user: Annotated[User, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
    q: str = Query(..., min_length=1, max_length=200),
    kind: str = Query(..., pattern="^(movie|series)$"),
) -> list[RequestSearchResultOut]:
    """Proxy the matching *arr lookup and annotate each hit with whether it
    is already in the library or already has an open request."""
    _require_enabled(kind)
    try:
        if kind == KIND_MOVIE:
            with RadarrClient(*arr_settings.creds("radarr")) as rc:
                raw = rc.movie_lookup(q)
        else:
            with SonarrClient(*arr_settings.creds("sonarr")) as sc:
                raw = sc.series_lookup(q)
    except ArrClientError:
        raise HTTPException(status_code=502, detail="arr_lookup_failed")

    open_ids = _open_request_ids(db, kind)

    results: list[RequestSearchResultOut] = []
    for p in raw or []:
        if kind == KIND_MOVIE:
            ext = p.get("tmdbId")
            if not ext:
                continue
            ext = str(ext)
            in_lib = db.scalar(
                select(Movie.id).where(Movie.tmdb_id == int(ext)).limit(1)
            ) is not None
        else:
            ext = p.get("tvdbId")
            if not ext:
                continue
            ext = str(ext)
            in_lib = db.scalar(
                select(Series.id).where(Series.tvdb_id == int(ext)).limit(1)
            ) is not None
        results.append(
            RequestSearchResultOut(
                kind=kind,
                external_id=ext,
                title=p.get("title") or "Untitled",
                year=p.get("year"),
                poster_url=_poster_from_images(p.get("images")),
                overview=p.get("overview"),
                in_library=in_lib,
                requested=ext in open_ids,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Create + my requests (any user)
# ---------------------------------------------------------------------------
@router.post("", response_model=RequestOut, status_code=201)
def create_request(
    body: RequestCreate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> RequestOut:
    """File a request. Deduped against any existing non-denied request for
    the same (kind, external_id) by the partial unique index; a duplicate
    returns 409."""
    _require_enabled(body.kind)
    existing = db.scalar(
        select(Request).where(
            Request.kind == body.kind,
            Request.external_id == body.external_id,
            Request.status != STATUS_DENIED,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="already_requested")

    req = Request(
        user_id=user.id,
        kind=body.kind,
        title=body.title,
        year=body.year,
        external_id=body.external_id,
        poster_url=trusted_poster_url(body.poster_url),
        status=STATUS_PENDING,
    )
    db.add(req)
    try:
        if user.role != UserRole.admin:
            db.flush()
            notifications.notify_admins_new_request(db, req, user)
        db.commit()
    except IntegrityError:
        # Lost a race against the partial unique index. Treat as a dup.
        db.rollback()
        raise HTTPException(status_code=409, detail="already_requested")
    db.refresh(req)
    if user.role == UserRole.admin:
        # An admin's own request needs no approval: add it now. If the *arr
        # refuses, the error goes back and the row stays pending in the queue.
        _approve_in_arr(db, req)
    return _to_out(req)


@router.get("/mine", response_model=list[RequestOut])
def my_requests(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[RequestOut]:
    rows = db.scalars(
        select(Request)
        .where(Request.user_id == user.id)
        .order_by(Request.created_at.desc())
    ).all()
    return [_to_out(r) for r in rows]


# ---------------------------------------------------------------------------
# In-app notifications (the caller's own). Same router so the web BFF and the
# tunnel rule for /api/requests/* already cover them.
# ---------------------------------------------------------------------------
def _unread(db: Session, user: User) -> int:
    return db.scalar(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == user.id, Notification.read_at.is_(None),
            Notification.kind.in_(REQUEST_KINDS),
        )
    ) or 0


@router.get("/notifications", response_model=NotificationListOut)
def list_notifications(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
) -> NotificationListOut:
    rows = db.scalars(
        select(Notification).where(
            Notification.user_id == user.id, Notification.kind.in_(REQUEST_KINDS))
        .order_by(Notification.created_at.desc(), Notification.id)
        .limit(limit)
    ).all()
    items = [
        NotificationOut(
            id=n.id, kind=n.kind, title=n.title, body=n.body,
            request_id=n.request_id, created_at=n.created_at, read=n.read_at is not None,
        )
        for n in rows
    ]
    return NotificationListOut(unread=_unread(db, user), items=items)


@router.post("/notifications/read", response_model=NotificationListOut)
def mark_notifications_read(
    body: NotificationsRead,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> NotificationListOut:
    """Mark the given notifications (or all) read. Only the caller's own rows
    can change; another user's ids are ignored."""
    stmt = update(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None),
        Notification.kind.in_(REQUEST_KINDS),
    )
    if body.ids is not None:
        stmt = stmt.where(Notification.id.in_(body.ids))
    db.execute(stmt.values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return list_notifications(user, db, limit=50)


# ---------------------------------------------------------------------------
# Admin: list + approve + deny
# ---------------------------------------------------------------------------
@router.get("", response_model=list[RequestOut])
def list_requests(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    status: Optional[str] = Query(
        default=None, pattern="^(pending|approved|denied|available)$",
    ),
) -> list[RequestOut]:
    """All requests, newest first, optionally filtered by status. Each row
    carries the requester's display name for the admin queue."""
    stmt = (
        select(Request, User.display_name)
        .join(User, User.id == Request.user_id)
        .order_by(Request.created_at.desc())
    )
    if status is not None:
        stmt = stmt.where(Request.status == status)
    rows = db.execute(stmt).all()
    return [_to_out(r, requested_by=name) for r, name in rows]


@router.post("/{request_id}/approve", response_model=RequestOut)
def approve_request(
    request_id: uuid.UUID,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> RequestOut:
    """Approve a pending request and add it to Radarr/Sonarr.

    Quality profile id and root folder come from settings, not hardcoded;
    an unset pair is a 422 so a misconfigured deploy fails loudly instead of
    silently dropping the request. Status flips to approved; the sync job
    later flips it to available when the file lands."""
    req = db.get(Request, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="request_not_found")
    _approve_in_arr(db, req)
    return _to_out(req)


@router.post("/{request_id}/deny", response_model=RequestOut)
def deny_request(
    request_id: uuid.UUID,
    body: RequestDeny,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> RequestOut:
    """Deny a request with an optional note. Denied rows free the
    (kind, external_id) slot so the title can be requested again later."""
    req = db.get(Request, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="request_not_found")
    # An approved or available title is already in the *arr; denying it would free its
    # slot and tell the requester no while the title is coming. The claim is atomic, so a
    # deny racing an approve gets the 409 and sends no notification.
    _claim_pending(
        db, req.id, status=STATUS_DENIED, note=body.note,
        resolved_at=datetime.now(timezone.utc),
    )
    notifications.notify_denied(db, req, body.note)
    db.commit()
    db.refresh(req)
    return _to_out(req)


@router.post("/{request_id}/retry-search", response_model=RequestOut)
def retry_search(
    request_id: uuid.UUID,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> RequestOut:
    """Ask Radarr/Sonarr to search again for an approved request that has not
    arrived (the stuck flag's action). 409 `not_in_arr` when the app no longer
    holds the title (an admin removed it there): approve a fresh request instead."""
    req = db.get(Request, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="request_not_found")
    if req.status != STATUS_APPROVED:
        raise HTTPException(status_code=409, detail=f"request_not_approved: {req.status}")
    try:
        if req.kind == KIND_MOVIE:
            with RadarrClient(*arr_settings.creds("radarr")) as rc:
                item = rc.find_movie(int(req.external_id))
                if item is not None:
                    rc.search_movie(int(item["id"]))
        else:
            with SonarrClient(*arr_settings.creds("sonarr")) as sc:
                item = sc.find_series(int(req.external_id))
                if item is not None:
                    sc.search_series(int(item["id"]))
    except ArrClientError:
        raise HTTPException(status_code=502, detail="arr_search_failed")
    if item is None:
        raise HTTPException(status_code=409, detail="not_in_arr")
    return _to_out(req)
