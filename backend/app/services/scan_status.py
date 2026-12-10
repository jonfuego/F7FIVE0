"""State of the library folder scan, for Admin and the empty library pages.

Kept in `app_settings` under `folder_scan_status` so every process and the
web app read the same thing:

    {state: "idle" | "running", started_at, finished_at, current_library,
     scope: null | ["movies", ...], libraries: {movies | tv | music: {state,
     seen, added, probed, missing, errors}}, last_error}

`scope` is the list of libraries the running (or last) scan was asked to do;
null means every library the scanner owns. A scan of one library keeps the
other libraries' last results.

A library's `state` is queued, running, done, or failed. The scan writes this
at the start, at every batch commit, and at the end. Nothing here commits:
the caller does (the scan commits the status together with the rows it just
saved, so what Admin shows is never ahead of what the library holds).

If the API process dies mid-scan, `running` would stay forever. API startup
calls `reset_stale`, which turns it into `idle` with a `last_error` that says
the last scan was interrupted.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.services import app_settings

KEY = "folder_scan_status"

# The music-videos scan is its own job (Admin > Library > Scan music videos) and
# runs on the same one-at-a-time, write-as-you-go idea as the folder scan, so it
# gets a sibling key with its own block. Its shape is flatter than the folder
# scan: one walk, a file total counted up front, and a running count.
MV_KEY = "music_videos_scan_status"

INTERRUPTED = "The last scan was interrupted (the server stopped before it finished)."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _blank() -> dict:
    return {
        "state": "idle", "started_at": None, "finished_at": None,
        "current_library": None, "scope": None, "libraries": {}, "last_error": None,
    }


def read(db: Session) -> dict:
    """The stored status, with every field present."""
    out = _blank()
    stored = app_settings.get(db, KEY)
    if stored:
        out.update({k: v for k, v in stored.items() if k in out})
        if not isinstance(out["libraries"], dict):
            out["libraries"] = {}
    return out


def is_running(db: Session) -> bool:
    return read(db)["state"] == "running"


def begin(db: Session, *, force: bool = False, only: Optional[list] = None) -> bool:
    """Mark a scan as running. False (and nothing changes) when one is already
    marked running, unless `force` (the scan job itself, which restarts the
    record it was queued under). `only` names the libraries this scan covers;
    the other libraries keep their last result."""
    current = read(db)
    if current["state"] == "running" and not force:
        return False
    scope = list(only) if only else None
    kept = {}
    if scope is not None:
        kept = {k: v for k, v in current["libraries"].items() if k not in scope}
    app_settings.put(db, KEY, {
        "state": "running", "started_at": _now(),
        # The last finished time stays until this scan finishes.
        "finished_at": current["finished_at"],
        "current_library": None, "scope": scope, "libraries": kept, "last_error": None,
    })
    return True


def _counts(label: str, state: str, stats) -> dict:
    added = {"movies": "movies", "tv": "episodes", "music": "tracks", "podcasts": "podcast_episodes"}[label]
    return {
        "state": state,
        "total": getattr(stats, "files_total", 0),
        "seen": stats.files_seen,
        "added": getattr(stats, added),
        "probed": stats.files_probed,
        "missing": stats.files_missing,
        "errors": stats.errors,
        "warnings": list(getattr(stats, "warnings", None) or []),
        # The per-file errors behind the count ({path, reason}, capped), for the
        # Scans row's error list.
        "error_items": list(getattr(stats, "error_items", None) or [])[:50],
    }


def set_library(db: Session, label: str, state: str, stats, error: Optional[str] = None) -> None:
    """Record one library's state and counts. `error` also becomes `last_error`."""
    current = read(db)
    current["libraries"][label] = _counts(label, state, stats)
    if state == "running":
        current["current_library"] = label
    elif current["current_library"] == label:
        current["current_library"] = None
    if error:
        current["last_error"] = error
    app_settings.put(db, KEY, current)


def finish(db: Session, error: Optional[str] = None) -> None:
    """The scan is over. A library failure recorded earlier stays as `last_error`."""
    current = read(db)
    current["state"] = "idle"
    current["finished_at"] = _now()
    current["current_library"] = None
    if error:
        current["last_error"] = error
    app_settings.put(db, KEY, current)


def reset_stale(db: Session) -> bool:
    """On API start: a `running` record belongs to a process that is gone.
    Covers the folder scan, the music-videos scan, the *arr sync and the podcast
    feed refresh; returns True when any of them was reset."""
    folder = _reset_stale_folder(db)
    music_videos = mv_reset_stale(db)
    arr = arr_reset_stale(db)
    podcasts = pr_reset_stale(db)
    return folder or music_videos or arr or podcasts


def _reset_stale_folder(db: Session) -> bool:
    current = read(db)
    if current["state"] != "running":
        return False
    current["state"] = "idle"
    current["current_library"] = None
    current["last_error"] = INTERRUPTED
    for lib in current["libraries"].values():
        if isinstance(lib, dict) and lib.get("state") in ("queued", "running"):
            lib["state"] = "interrupted"
    app_settings.put(db, KEY, current)
    return True


def scan_state(db: Session) -> dict:
    """What every signed-in user may see: whether a scan is running, and when
    the last one finished."""
    current = read(db)
    return {"running": current["state"] == "running", "finished_at": current["finished_at"]}


# ---------------------------------------------------------------------------
# Music-videos scan (sibling key, one walk)
# ---------------------------------------------------------------------------
def _mv_blank() -> dict:
    return {
        "state": "idle", "started_at": None, "finished_at": None,
        "total": 0, "count": 0, "added": 0, "missing": 0, "errors": 0,
        "last_error": None,
    }


def mv_read(db: Session) -> dict:
    """The stored music-videos scan status, with every field present."""
    out = _mv_blank()
    stored = app_settings.get(db, MV_KEY)
    if stored:
        out.update({k: v for k, v in stored.items() if k in out})
    return out


def mv_is_running(db: Session) -> bool:
    return mv_read(db)["state"] == "running"


def mv_begin(db: Session, *, force: bool = False) -> bool:
    """Mark the music-videos scan as running. False (nothing changes) when one
    is already running, unless `force` (the scan job restarting its own
    record)."""
    current = mv_read(db)
    if current["state"] == "running" and not force:
        return False
    app_settings.put(db, MV_KEY, {
        "state": "running", "started_at": _now(),
        # The last finished time stays until this scan finishes.
        "finished_at": current["finished_at"],
        "total": 0, "count": 0, "added": 0, "missing": 0, "errors": 0,
        "last_error": None,
    })
    return True


def _mv_apply(current: dict, stats) -> None:
    current["total"] = stats.files_total
    current["count"] = stats.files_seen
    current["added"] = stats.videos_upserted
    current["missing"] = stats.files_missing
    current["errors"] = stats.errors


def mv_progress(db: Session, stats, error: Optional[str] = None) -> None:
    """Record the file total (counted up front) and the running count and
    tallies from a music-videos ScanStats, so Admin can draw an `x of y` bar."""
    current = mv_read(db)
    _mv_apply(current, stats)
    if error:
        current["last_error"] = error
    app_settings.put(db, MV_KEY, current)


def mv_finish(db: Session, stats=None, error: Optional[str] = None) -> None:
    """The music-videos scan is over. A final set of counts and the last error
    are recorded alongside the finished time."""
    current = mv_read(db)
    current["state"] = "idle"
    current["finished_at"] = _now()
    if stats is not None:
        _mv_apply(current, stats)
    if error:
        current["last_error"] = error
    app_settings.put(db, MV_KEY, current)


def mv_reset_stale(db: Session) -> bool:
    """On API start: a `running` music-videos record belongs to a process that
    is gone."""
    current = mv_read(db)
    if current["state"] != "running":
        return False
    current["state"] = "idle"
    current["last_error"] = INTERRUPTED
    app_settings.put(db, MV_KEY, current)
    return True


# ---------------------------------------------------------------------------
# *arr sync (sibling key, one app after another)
# ---------------------------------------------------------------------------
ARR_KEY = "arr_sync_status"


def _arr_blank() -> dict:
    return {
        "state": "idle", "started_at": None, "finished_at": None,
        "current_app": None, "apps": {}, "last_error": None,
    }


def arr_read(db: Session) -> dict:
    """The stored *arr sync status, with every field present:

        {state: "idle" | "running", started_at, finished_at, current_app,
         apps: {radarr | sonarr | lidarr: {state, synced, errors, done, total,
                ready, missing, refused, updated_at}}, last_error}

    An app's `state` is queued, running, done, failed or interrupted; `synced`
    is the items it brought in (movies, series, artists). While it runs, `total`
    is how many items the app listed (known up front), `done` how many are
    saved so far, `ready` / `missing` / `errors` / `refused` count what
    happened to their files, and `updated_at` is when the entry was last
    written, so Admin can tell a sync that stopped moving. The sync saves in
    batches (sync.BATCH_SIZE) and writes this after each one, so `done` is
    never ahead of what the library holds."""
    out = _arr_blank()
    stored = app_settings.get(db, ARR_KEY)
    if stored:
        out.update({k: v for k, v in stored.items() if k in out})
        if not isinstance(out["apps"], dict):
            out["apps"] = {}
    return out


def arr_is_running(db: Session) -> bool:
    return arr_read(db)["state"] == "running"


def arr_begin(db: Session, apps: list, *, force: bool = False) -> bool:
    """Mark the *arr sync as running for `apps`. False (nothing changes) when
    one is already running, unless `force` (the job restarting its record).
    Apps not in this run keep their last result."""
    current = arr_read(db)
    if current["state"] == "running" and not force:
        return False
    kept = {k: v for k, v in current["apps"].items() if k not in apps}
    for name in apps:
        entry = {"state": "queued", "synced": 0, "errors": 0}
        last_ok = (current["apps"].get(name) or {}).get("last_ok_at") if isinstance(current["apps"].get(name), dict) else None
        if last_ok:
            entry["last_ok_at"] = last_ok
        kept[name] = entry
    app_settings.put(db, ARR_KEY, {
        "state": "running", "started_at": _now(),
        "finished_at": current["finished_at"],
        "current_app": None, "apps": kept, "last_error": None,
    })
    return True


# The per-app progress fields the sync reports (see arr_read).
ARR_COUNT_KEYS = ("done", "total", "ready", "missing", "refused")


def arr_set_app(db: Session, name: str, state: str, synced: int = 0, errors: int = 0,
                error: Optional[str] = None, counts: Optional[dict] = None,
                warning: Optional[str] = None) -> None:
    """Record one app's state and counts. `error` also becomes `last_error`.
    `counts` (done, total, ready, missing, refused) adds the progress fields;
    `updated_at` is stamped whenever they are given.

    `unreachable` and `rejected` are warnings, not errors (spec v2 5.4): the entry gets `warning`
    (the sentence) and no `error`, and `last_error` is not touched, so the red lines under the
    list do not show it. `last_ok_at` is the last time the app finished clean: stamped on `done`,
    carried over from the previous entry on every other state."""
    current = arr_read(db)
    previous = current["apps"].get(name)
    entry = {"state": state, "synced": synced, "errors": errors}
    last_ok = _now() if state == "done" else (previous.get("last_ok_at") if isinstance(previous, dict) else None)
    if last_ok:
        entry["last_ok_at"] = last_ok
    if warning:
        entry["warning"] = warning
    if counts is not None:
        for key in ARR_COUNT_KEYS:
            entry[key] = int(counts.get(key, 0))
        if counts.get("missing_drive"):
            entry["missing_drive"] = str(counts["missing_drive"])
            entry["missing_drive_count"] = int(counts.get("missing_drive_count", 0))
        entry["updated_at"] = _now()
    current["apps"][name] = entry
    if state == "running":
        current["current_app"] = name
    elif current["current_app"] == name:
        current["current_app"] = None
    if error:
        current["last_error"] = error
    app_settings.put(db, ARR_KEY, current)


def arr_finish(db: Session, error: Optional[str] = None) -> None:
    """The *arr sync is over."""
    current = arr_read(db)
    current["state"] = "idle"
    current["finished_at"] = _now()
    current["current_app"] = None
    if error:
        current["last_error"] = error
    app_settings.put(db, ARR_KEY, current)


def arr_reset_stale(db: Session) -> bool:
    """On API start: a `running` *arr sync record belongs to a process that is
    gone."""
    current = arr_read(db)
    if current["state"] != "running":
        return False
    current["state"] = "idle"
    current["current_app"] = None
    current["last_error"] = INTERRUPTED
    for entry in current["apps"].values():
        if isinstance(entry, dict) and entry.get("state") in ("queued", "running"):
            entry["state"] = "interrupted"
    app_settings.put(db, ARR_KEY, current)
    return True


# ---------------------------------------------------------------------------
# Podcast feed refresh (sibling key, one pass over the shows people follow)
# ---------------------------------------------------------------------------
PODCAST_KEY = "podcast_refresh_status"


def _pr_blank() -> dict:
    return {
        "state": "idle", "started_at": None, "finished_at": None,
        "total": 0, "count": 0, "added": 0, "errors": 0, "last_error": None,
    }


def pr_read(db: Session) -> dict:
    """The stored podcast refresh status, with every field present:

        {state: "idle" | "running", started_at, finished_at, total (shows to
         refresh), count (shows done), added (new episodes), errors, last_error}
    """
    out = _pr_blank()
    stored = app_settings.get(db, PODCAST_KEY)
    if stored:
        out.update({k: v for k, v in stored.items() if k in out})
    return out


def pr_is_running(db: Session) -> bool:
    return pr_read(db)["state"] == "running"


def pr_begin(db: Session, *, force: bool = False) -> bool:
    """Mark the feed refresh as running. False (nothing changes) when one is
    already running, unless `force` (the job restarting its own record)."""
    current = pr_read(db)
    if current["state"] == "running" and not force:
        return False
    app_settings.put(db, PODCAST_KEY, {
        "state": "running", "started_at": _now(),
        # The last finished time stays until this refresh finishes.
        "finished_at": current["finished_at"],
        "total": 0, "count": 0, "added": 0, "errors": 0, "last_error": None,
    })
    return True


def pr_progress(db: Session, *, total: int, count: int, added: int, errors: int,
                error: Optional[str] = None) -> None:
    """Record the show total (counted up front) and the running tallies."""
    current = pr_read(db)
    current.update(total=total, count=count, added=added, errors=errors)
    if error:
        current["last_error"] = error
    app_settings.put(db, PODCAST_KEY, current)


def pr_finish(db: Session, error: Optional[str] = None) -> None:
    """The refresh is over. The last error stays alongside the finished time."""
    current = pr_read(db)
    current["state"] = "idle"
    current["finished_at"] = _now()
    if error:
        current["last_error"] = error
    app_settings.put(db, PODCAST_KEY, current)


def pr_reset_stale(db: Session) -> bool:
    """On API start: a `running` refresh record belongs to a process that is
    gone."""
    current = pr_read(db)
    if current["state"] != "running":
        return False
    current["state"] = "idle"
    current["last_error"] = INTERRUPTED
    app_settings.put(db, PODCAST_KEY, current)
    return True
