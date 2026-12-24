"""Admin settings for Watch Together (spec section 4, `app_settings` keys).

Read only through `get()`, never raw: a small per-process cache (a few seconds, so
turning rooms off in Admin is felt by the next ticker pass and the next request),
replaced at once by `put()`.

  rooms:enabled         bool   default ON (Q4, Jon 2026-12-23: on at release; the admin
                               switch stays and a stored value always wins)
  rooms:max_members     int    default 6, bounds 2..12
  rooms:retention_days  int    default 7, bounds 1..365
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app.services import app_settings

KEY_ENABLED = "rooms:enabled"
KEY_MAX_MEMBERS = "rooms:max_members"
KEY_RETENTION = "rooms:retention_days"

DEFAULT_ENABLED = True
DEFAULT_MAX_MEMBERS = 6
MAX_MEMBERS_BOUNDS = (2, 12)
DEFAULT_RETENTION_DAYS = 7
RETENTION_BOUNDS = (1, 365)

_TTL_SEC = 5.0
_lock = threading.Lock()
_cache: dict = {"value": None, "loaded_at": 0.0}


@dataclass(frozen=True)
class RoomSettings:
    enabled: bool = DEFAULT_ENABLED
    max_members: int = DEFAULT_MAX_MEMBERS
    retention_days: int = DEFAULT_RETENTION_DAYS


def reset_cache() -> None:
    with _lock:
        _cache["value"] = None
        _cache["loaded_at"] = 0.0


def _int(row: Optional[dict], default: int, bounds: tuple[int, int]) -> int:
    v = (row or {}).get("value")
    if isinstance(v, bool) or not isinstance(v, int):
        return default
    return min(max(v, bounds[0]), bounds[1])


def _enabled(row: Optional[dict]) -> bool:
    """ON when no admin has ever chosen (no row, or a row without a value). Once a
    value is stored only a real `True` counts: a damaged row reads as off, never as
    the default."""
    if not row or "value" not in row:
        return DEFAULT_ENABLED
    return row["value"] is True


def _load(db: Session) -> RoomSettings:
    return RoomSettings(
        enabled=_enabled(app_settings.get(db, KEY_ENABLED)),
        max_members=_int(app_settings.get(db, KEY_MAX_MEMBERS), DEFAULT_MAX_MEMBERS,
                         MAX_MEMBERS_BOUNDS),
        retention_days=_int(app_settings.get(db, KEY_RETENTION), DEFAULT_RETENTION_DAYS,
                            RETENTION_BOUNDS),
    )


def get(db: Session) -> RoomSettings:
    now = time.monotonic()
    with _lock:
        cached = _cache["value"]
        if cached is not None and now - _cache["loaded_at"] < _TTL_SEC:
            return cached
    value = _load(db)
    with _lock:
        _cache["value"] = value
        _cache["loaded_at"] = now
    return value


def enabled(db: Session) -> bool:
    return get(db).enabled


def enabled_for_features() -> bool:
    """For the unauthenticated features endpoint, which has no session of its own:
    answers from the cache, or opens one short session when it is stale. A database
    that cannot answer reads as off."""
    now = time.monotonic()
    with _lock:
        cached = _cache["value"]
        if cached is not None and now - _cache["loaded_at"] < _TTL_SEC:
            return cached.enabled
    try:
        from app.db import db_session

        with db_session() as db:
            return get(db).enabled
    except Exception:
        return False


def put(db: Session, *, enabled: Optional[bool] = None, max_members: Optional[int] = None,
        retention_days: Optional[int] = None) -> RoomSettings:
    """Save the given fields (bounds are checked by the caller, which answers 422).
    Flushes; the caller commits. The cache is replaced after the commit by the
    caller calling `reset_cache()`; `put` also resets it so a same-session read
    sees the change."""
    if enabled is not None:
        app_settings.put(db, KEY_ENABLED, {"value": bool(enabled)})
    if max_members is not None:
        app_settings.put(db, KEY_MAX_MEMBERS, {"value": int(max_members)})
    if retention_days is not None:
        app_settings.put(db, KEY_RETENTION, {"value": int(retention_days)})
    reset_cache()
    return _load(db)
