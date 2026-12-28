"""APScheduler bootstrap for the F7FIVE0 API process.

One BackgroundScheduler per process. Started from the FastAPI lifespan,
shut down on app exit. Jobs run with their own DB session via `db_session()`.
"""
from __future__ import annotations

import logging
import random
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import STATE_RUNNING
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.db import SessionLocal, db_session
from app.services import (
    arr_settings, folder_base_report, library_folders, live_hub, nas_auth, scan_library, scan_music_videos, scan_status,
    sync, updates,
)


log = logging.getLogger("f7five0.scheduler")

_scheduler: Optional[BackgroundScheduler] = None

# Job id constants so we can add/remove idempotently.
JOB_PASS_WATCHDOG = "folder_scan_watchdog"
JOB_MUSIC_VIDEOS_SCAN = "music_videos_scan"
JOB_FOLDER_SCAN = "folder_scan"
JOB_AUDIO_ANALYSIS = "audio_analysis"
JOB_UPDATE_CHECK = "update_check"
JOB_ART_COPIES = "art_copies_backfill"
JOB_LIBRARY_ID_BACKFILL = "library_id_backfill"
JOB_MOVIE_GENRES = "movie_genres_backfill"
JOB_ARTIST_ART = "artist_art_autofill"
JOB_ARTIST_BIOS = "artist_bios_backfill"
JOB_PODCAST_REFRESH = "podcast_refresh"
JOB_PODCAST_DOWNLOAD = "podcast_download"
JOB_DUCKDNS = "duckdns_refresh"
JOB_COLLECTIONS_SYNC = "collections_sync"
JOB_BULK_ACTION = "bulk_action"
JOB_ORGANIZER_PREVIEW = "organizer_preview"
JOB_ORGANIZER_APPLY = "organizer_apply"
JOB_ORGANIZER_UNDO = "organizer_undo"
JOB_ROOM_TICK = "room_tick"

# Once a day, give or take an hour, so a fleet of servers doesn't hit GitHub
# at the same second. Checking never installs anything.
UPDATE_CHECK_JITTER_SEC = 3600

# Defer enrichment a few seconds. Callers schedule it only after the row's
# transaction has committed (the scan and the *arr sync both do); the delay is
# a spacing, not what makes the row visible.
ENRICH_DELAY_SEC = 5

# Gap after each movie the genres backfill has to look up at TMDB.
MOVIE_GENRES_PAUSE_SEC = 0.25

# Gap after each artist the bio backfill asks Wikidata and Wikipedia about.
ARTIST_BIOS_PAUSE_SEC = 0.5

# One pass at a time in this process. `run_pass` is the ONLY owner of this lock
# (the queue worker and the synchronous compat wrappers both call it, and no
# caller may hold it), so a direct call and the worker can never overlap and
# nothing re-takes it from inside.
_exec_lock = threading.Lock()

# The pending-request state. One Condition guards all of it (its lock is the
# only lock that protects queue state; it is never held while a pass runs and
# never nested with _exec_lock or the organizer lock).
_cond = threading.Condition()
_all_mode: Optional[str] = None          # None | "details" | "full"
_lib_mode: dict = {}                     # library -> "details" | "full"
_refresh: set = set()                    # {(app, arr_id)} from webhooks
_broad_details: set[str] = set()          # named requests for all details, not just webhook IDs
_stop = False
_worker: Optional[threading.Thread] = None
_busy = False                            # informational only, never read to dispatch

_MODE_RANK = {None: 0, "details": 1, "full": 2}
SCAN_LIBRARIES = ("movies", "tv", "music", "podcasts")
ARR_LIBRARIES = ("movies", "tv", "music")
LIBRARY_APP = {"movies": "radarr", "tv": "sonarr", "music": "lidarr"}
ORGANIZER_WAIT_SEC = 60

# One artist art auto-fill run at a time, even if a queued run starts while
# the previous one is still walking artists.
_artist_art_lock = threading.Lock()

# One podcast feed refresh at a time in this process: the hourly job, Admin's
# "Refresh feeds" and an OPML import can all be queued together.
_podcast_refresh_lock = threading.Lock()

# Bulk action lock is owned by bulk_actions.py (module-level); we just queue the job here.

# At most two episode downloads at once, however many are queued (auto-download
# can queue a whole back catalogue's worth of new episodes on a busy day).
_podcast_download_slots = threading.BoundedSemaphore(2)


def _arr_status(fn, *args, **kwargs) -> None:
    """Write the *arr sync status in its own short session, so Admin sees it
    while the sync's own session is still open. A failed write is logged, not
    raised: the status must never stop a sync."""
    db = SessionLocal()
    try:
        fn(db, *args, **kwargs)
        db.commit()
    except Exception:
        log.exception("could not write the *arr sync status")
        db.rollback()
    finally:
        db.close()


def _arr_details_body(names: list, refresh: Optional[dict[str, set[int]]] = None) -> None:
    """The *arr details stage for these apps. Owns its own sessions and writes
    the *arr sync status (`arr_sync_status`) along the way. Only `run_pass`
    calls it, under the pass lock, so it never overlaps a scan."""
    stats = None
    error = None
    if not names:
        return
    _arr_status(scan_status.arr_begin, names, force=True)

    def progress(app, state, synced, errors, err, counts=None, warning=None):
        _arr_status(scan_status.arr_set_app, app, state, synced, errors, err, counts, warning=warning)

    try:
        # full_sync commits as it goes (a batch at a time), so the rows show
        # up while an app runs and a failure keeps what was saved. Do not
        # wrap the pass in one commit-on-exit block.
        db = SessionLocal()
        try:
            stats = sync.full_sync(db, only=names, on_progress=progress, refresh=refresh)
            db.commit()
        finally:
            db.close()
    except Exception as exc:
        log.exception("*arr details stage raised")
        error = f"The sync stopped: {exc}"
    if stats is not None:
        # What each app left alone (deferred, refused, merge alias not used), for Admin. Only an app that ended
        # `done` and ran a full pass says anything new: one that went away keeps its last list, and a webhook
        # refresh of named items does not see the rest of the app's records.
        for app in sorted(stats.apps_ok - set(refresh or {})):
            _arr_status(scan_status.arr_set_left_alone, app, [i for i in stats.left_alone if i["app"] == app])
    _arr_status(scan_status.arr_finish, error)
    # The session has committed; the rows are visible to the enrichment jobs.
    sync.schedule_pending_enrichment(stats)
    # Sync collections after the details stage commits new movies.
    trigger_collections_sync(delay_sec=ENRICH_DELAY_SEC)


def _run_full_sync(apps: Optional[list] = None) -> None:
    """Synchronous compatibility entry for tests and the CLI: a details-only
    pass for these apps' libraries (none = every app that has a key), run now
    through `run_pass`. Production code calls `request_pass`."""
    names = [a for a in (apps or arr_settings.APPS) if arr_settings.configured(a)]
    libs = [lib for lib, app in LIBRARY_APP.items() if app in names]
    if not libs:
        if apps:
            # Asked for apps that have no key any more: close the record
            # Admin's button opened, so it does not stay "running".
            _arr_status(scan_status.arr_finish)
        return
    batch = _Batch(all_mode=None, lib_mode={lib: "details" for lib in libs}, refresh=set())
    if run_pass(batch) == "deferred":
        log.warning("an organizer run is active; skipping the *arr sync")


def _run_music_videos_scan() -> None:
    """Scheduler-invoked wrapper around the music-videos filesystem scan.
    Owns its own session and writes its status block as it goes (the file total
    up front, then a running count at every batch, then the finished time), the
    same way the folder scan does. The walk touches the NAS on every iteration
    so callers should not block on it."""
    error = None
    stats = None
    db = SessionLocal()
    try:
        scan_status.mv_begin(db, force=True)
        db.commit()

        def progress(st, err=None):
            # Save the rows found so far together with the status, so Admin's
            # count never runs ahead of what the library holds.
            scan_status.mv_progress(db, st, err)
            db.commit()

        # Connect any saved NAS sign-ins before walking folders, so a UNC
        # share is readable for this scan. Cheap when already connected.
        nas_auth.ensure_all(db)
        stats = scan_music_videos.scan(db, on_progress=progress)
        db.commit()
    except Exception as exc:
        log.exception("music_videos scan raised")
        db.rollback()
        error = f"The scan stopped: {exc}"
    finally:
        try:
            scan_status.mv_finish(db, stats, error)
            db.commit()
        except Exception:
            log.exception("could not record the end of the music_videos scan")
            db.rollback()
        db.close()
        # New videos mean new artists; give the ones with no picture one.
        trigger_artist_art_autofill(delay_sec=ENRICH_DELAY_SEC)


def _scan_folders(only: Optional[list] = None) -> bool:
    """One pass over the library folders. The scan saves as it goes (every
    batch and at the end of each library, see scan_library), so this owns its
    session and does not wrap the pass in one commit-on-exit block. Admin's
    scan status is written along the way. `only` names the libraries to scan
    (Admin's per-library buttons); none means every library this scanner owns.
    Returns whether a music-videos folder is configured and should now be
    scanned: always False for a scan of named libraries."""
    has_music_videos = False
    error = None
    db = SessionLocal()
    try:
        scan_status.begin(db, force=True, only=only)
        db.commit()

        def progress(label, state, stats, err=None):
            scan_status.set_library(db, label, state, stats, err)

        # Connect any saved NAS sign-ins before walking folders, so a UNC
        # share is readable for this scan. Cheap when already connected.
        nas_auth.ensure_all(db)
        # On an env-only install, make one library per kind so library_id is
        # assignable during the scan. A no-op once an admin manages folders.
        if library_folders.ensure_seeded(db):
            db.commit()
        if only is None:
            scan_library.scan_all(db, on_progress=progress)
        else:
            scan_library.scan_all(db, on_progress=progress, only=only)
        if only is None:
            has_music_videos = bool(library_folders.folders(db, "music_videos"))
        db.commit()
        # Fold same-library twin movies (older scans made one per folder) into one
        # movie with several versions. Never merges across libraries.
        try:
            from app.services import movie_versions
            merged = movie_versions.merge_twins(db)
            if merged:
                log.info("merged %d twin movies into versions", merged)
        except Exception:
            log.exception("movie twins merge raised")
            db.rollback()
        # Everything is saved: re-queue enrichment for rows that missed it.
        try:
            scan_library.schedule_catch_up(db)
        except Exception:
            log.exception("enrichment catch-up raised")
        # Movies that were matched but enriched before genres were saved.
        trigger_movie_genres_backfill(delay_sec=ENRICH_DELAY_SEC)
        # Artists the scan just added that have no picture of their own.
        trigger_artist_art_autofill(delay_sec=ENRICH_DELAY_SEC)
        # Artists with a saved Wikipedia or Wikidata link and no bio yet.
        trigger_artist_bios_backfill(delay_sec=ENRICH_DELAY_SEC)
        # Sync TMDB collection memberships after the scan commits new movies.
        trigger_collections_sync(delay_sec=ENRICH_DELAY_SEC)
    except Exception as exc:
        log.exception("folder scan raised")
        db.rollback()
        error = f"The scan stopped: {exc}"
    finally:
        try:
            scan_status.finish(db, error)
            db.commit()
        except Exception:
            log.exception("could not record the end of the folder scan")
            db.rollback()
        db.close()
    return has_music_videos


def _run_folder_scan(only: Optional[list] = None) -> None:
    """Synchronous compatibility entry for tests and the CLI: a full pass (folder
    scan, then *arr details when an app is set) for `only` (none = every
    library), run now through `run_pass`, then the music-videos scan when it
    applies. Production code calls `request_pass`."""
    if only:
        batch = _Batch(all_mode=None, lib_mode={lib: "full" for lib in only}, refresh=set())
    else:
        batch = _Batch(all_mode="full", lib_mode={}, refresh=set())
    if run_pass(batch) == "deferred":
        log.warning("an organizer run is active; skipping folder scan")


def _effective_modes(all_mode: Optional[str], lib_mode: dict) -> dict:
    """Per library, the stronger of its own request and the all-libraries one
    (`full` beats `details`; nothing is ever lowered). Podcasts and music videos
    have no details stage: they run only for `full`. Libraries with neither
    request are absent."""
    out: dict = {}
    for lib in ARR_LIBRARIES + ("podcasts", "music_videos"):
        mode = max(lib_mode.get(lib), all_mode, key=lambda m: _MODE_RANK[m])
        if lib in ("podcasts", "music_videos"):
            if mode == "full":
                out[lib] = "full"
        elif mode is not None:
            out[lib] = mode
    return out


class _Batch:
    """What the worker took from the pending state: the raw request union (kept
    so a deferred batch can be merged back unchanged), not yet resolved."""

    def __init__(self, all_mode: Optional[str], lib_mode: dict, refresh: set, broad_details=()) -> None:
        self.all_mode = all_mode
        self.lib_mode = dict(lib_mode)
        self.refresh = set(refresh)
        self.broad_details = set(broad_details)

    def modes(self) -> dict:
        return _effective_modes(self.all_mode, self.lib_mode)


def _pass_seam(name: str) -> None:
    """Test hook: a no-op unless a test replaces `_seam_hook`. Called with NO
    lock held, at before_take, after_take, mid_pass, after_pass_before_recheck
    and after_wait, so a test can inject a request at exactly those points."""
    hook = _seam_hook
    if hook is not None:
        hook(name)


_seam_hook = None


def _execute_batch(batch: "_Batch") -> None:
    """Run one batch: the folder scan for the libraries asked `full`, then the
    *arr details for the keyed libraries asked `full` or `details`, then the
    music-videos scan, the live-hub event and the audio-analysis re-arm. Only
    `run_pass` calls this, holding the pass lock and the organizer lock."""
    modes = batch.modes()
    scan_libs = [lib for lib in SCAN_LIBRARIES if modes.get(lib) == "full"]
    has_music_videos = False
    if batch.all_mode == "full":
        has_music_videos = _scan_folders(None)
    elif scan_libs:
        has_music_videos = _scan_folders(scan_libs)
    _pass_seam("mid_pass")
    apps = [LIBRARY_APP[lib] for lib in ARR_LIBRARIES
            if lib in modes and arr_settings.configured(LIBRARY_APP[lib])]
    if apps:
        # A broad request still needs its full details stage when it coalesces
        # with a webhook for the same library.
        targeted: dict[str, set[int]] = {}
        if batch.all_mode is None:
            for lib, app in LIBRARY_APP.items():
                if lib not in batch.broad_details:
                    ids = {arr_id for source, arr_id in batch.refresh if source == app}
                    if ids:
                        targeted[app] = ids
        if targeted:
            _arr_details_body(apps, targeted)
        else:
            _arr_details_body(apps)
    adoption_kinds = [kind for kind in scan_libs if kind in folder_base_report.MEDIA_KINDS]
    if adoption_kinds:
        with SessionLocal() as db:
            folder_base_report.finish(db, adoption_kinds)
    if has_music_videos or modes.get("music_videos") == "full":
        _run_music_videos_scan()
    # One harmless real live-channel event, proving the hub end to end: the
    # library scan finished. Connected web/app clients can refresh instead of
    # waiting for their next poll. Fire-and-forget; a publish with no listeners
    # is a no-op (see services/live_hub).
    try:
        live_hub.publish("library.scan_finished", {"music_videos": has_music_videos})
    except Exception:
        log.exception("publishing library.scan_finished raised")
    # Catch newly imported tracks even when there were no fold commits.
    if "music" in modes:
        _kick_audio_analysis()


def run_pass(batch: "_Batch") -> str:
    """The ONLY function that takes the pass lock and the organizer lock. It
    holds the organizer lock for the whole pass (taking it IS the check, so an
    organizer run cannot start between a check and the scan). Returns "done",
    or "deferred" when the organizer holds its lock: nothing ran and the caller
    keeps the batch. Every exception from the pass is caught and logged."""
    from app.services import organizer
    with _exec_lock:
        if not organizer.try_take_lock():
            return "deferred"
        try:
            _execute_batch(batch)
        except Exception:
            log.exception("library pass raised")
        finally:
            organizer.release_lock()
    return "done"


# ---------------------------------------------------------------------------
# The request queue: one long-lived worker runs every pass
# ---------------------------------------------------------------------------
def request_pass(only: Optional[list] = None, mode: str = "full", refresh=()) -> None:
    """Ask for a library pass. A request only merges into the pending union and
    wakes the worker; it is accepted the moment it is in the union and is never
    withdrawn, whatever happens to the worker. `only=None` means every library
    and carries its own mode; a library's effective mode is the stronger of its
    own and the all-libraries one, taken when the worker takes the batch."""
    global _all_mode
    if mode not in ("details", "full"):
        raise ValueError(f"unknown pass mode: {mode!r}")
    refresh = {tuple(pair) for pair in refresh}
    targeted_apps = {app for app, _ in refresh}
    with _cond:
        if only is None:
            _all_mode = max(_all_mode, mode, key=lambda m: _MODE_RANK[m])
        else:
            for name in only:
                _lib_mode[name] = max(_lib_mode.get(name), mode, key=lambda m: _MODE_RANK[m])
                if name in LIBRARY_APP and LIBRARY_APP[name] not in targeted_apps:
                    _broad_details.add(name)
        _refresh.update(refresh)
        _cond.notify_all()
    ensure_worker()


def _has_pending() -> bool:
    return _all_mode is not None or bool(_lib_mode) or bool(_refresh)


def _take_pending() -> "_Batch":
    """Swap the pending union for an empty one. Caller holds `_cond`."""
    global _all_mode
    batch = _Batch(_all_mode, _lib_mode, _refresh, _broad_details)
    _all_mode = None
    _lib_mode.clear()
    _refresh.clear()
    _broad_details.clear()
    return batch


def _merge_back(batch: "_Batch") -> None:
    """Put a batch the pass did not run back into the pending union. Caller
    holds `_cond`. Modes only rise, so anything requested meanwhile is kept."""
    global _all_mode
    _all_mode = max(_all_mode, batch.all_mode, key=lambda m: _MODE_RANK[m])
    for name, mode in batch.lib_mode.items():
        _lib_mode[name] = max(_lib_mode.get(name), mode, key=lambda m: _MODE_RANK[m])
    _refresh.update(batch.refresh)
    _broad_details.update(batch.broad_details)


def _worker_loop() -> None:
    global _busy
    from app.services.organizer import is_organizer_running
    while True:
        _pass_seam("before_take")
        waited = False
        with _cond:
            while True:
                if _stop:
                    _busy = False
                    return
                if not _has_pending():
                    _busy = False
                    _cond.wait()
                    waited = True
                    continue
                if is_organizer_running():
                    # Leave the union intact; a new request wakes us, we look
                    # again and wait again. No retry job, nothing to duplicate.
                    _busy = False
                    _cond.wait(timeout=ORGANIZER_WAIT_SEC)
                    waited = True
                    continue
                batch = _take_pending()
                _busy = True
                break
        if waited:
            _pass_seam("after_wait")
        _pass_seam("after_take")
        outcome = "done"
        try:
            outcome = run_pass(batch)
        except Exception:
            log.exception("library pass raised")
        with _cond:
            _busy = False
        if outcome == "deferred":
            with _cond:
                _merge_back(batch)
                _cond.wait(timeout=ORGANIZER_WAIT_SEC)
        _pass_seam("after_pass_before_recheck")


def ensure_worker() -> None:
    """Start the worker if it is missing or dead. A failed start loses nothing:
    the pending union is untouched and the next request, the 60 s watchdog or
    the heartbeat tries again."""
    global _worker, _stop
    with _cond:
        if _stop:
            return
        if _worker is not None and _worker.is_alive():
            return
        try:
            t = threading.Thread(target=_worker_loop, name="library-pass-worker", daemon=True)
            t.start()
            _worker = t
        except Exception:
            _worker = None
            log.exception("could not start the library pass worker; will retry")


def pass_in_progress() -> bool:
    """True while a library pass is running or the worker has taken a batch and
    is about to run it. The organizer endpoints refuse (409 scan_running) then,
    because the pass holds the organizer lock for its whole length."""
    return _exec_lock.locked() or _busy


def stop_worker() -> None:
    """Ask the worker to end (shutdown). A pass in flight is not interrupted."""
    global _stop
    with _cond:
        _stop = True
        _cond.notify_all()


def reset_queue_for_tests() -> None:
    """Test helper: stop any worker, wait for it, and clear all queue state."""
    global _all_mode, _stop, _worker, _busy, _seam_hook
    with _cond:
        _stop = True
        _cond.notify_all()
        t = _worker
    if t is not None and t.is_alive():
        t.join(timeout=30)
    with _cond:
        _all_mode = None
        _lib_mode.clear()
        _refresh.clear()
        _broad_details.clear()
        _stop = False
        _worker = None
        _busy = False
    _seam_hook = None


def _run_update_check() -> None:
    """Scheduler-invoked check of GitHub for a newer release. Stores the answer
    for Admin > Updates (and its nav badge); a network failure is stored, not
    raised. It never starts an update."""
    try:
        with db_session() as db:
            updates.check_for_update(db)
    except Exception:
        log.exception("scheduled update check raised")


def _run_duckdns_refresh() -> None:
    """Scheduler-invoked DuckDNS update. Stores the answer under
    `duckdns_status`; never raises and never logs the URL or the token."""
    try:
        from app.services import duckdns
        with db_session() as db:
            duckdns.refresh(db)
    except Exception:
        log.warning("scheduled DuckDNS refresh failed")


def _run_room_tick() -> None:
    """Watch Together ticker (every 2 s): presence, holds, access, idle rooms. One
    pass at a time; never raises (a failed pass is logged and the next one runs)."""
    try:
        from app.services import rooms as rooms_service
        with db_session() as db:
            rooms_service.tick_all(db)
    except Exception:
        log.exception("room tick failed")


def _run_art_copies_backfill() -> None:
    """One-shot after boot: build the 300 / 600 px copies for art saved before
    they existed. Batched and paced, own session, never raises; a rerun creates
    nothing new (see art.backfill_art_copies)."""
    try:
        from app.services import art as art_service
        with db_session() as db:
            made = art_service.backfill_art_copies(db, pause_sec=0.2)
        log.info("art copies backfill: %d created", made)
    except Exception:
        log.exception("art copies backfill raised")


def _run_library_id_backfill() -> None:
    """Fill media_files.library_id for rows scanned before libraries existed.
    Batched and rerunnable; own session; never raises. Keeps going until a pass
    fills nothing (a path that matches no folder stays null, visible to all)."""
    try:
        with db_session() as db:
            total = 0
            while True:
                filled = library_folders.backfill_media_file_library_id(db)
                db.commit()
                total += filled
                if filled == 0:
                    break
        log.info("library_id backfill: %d media files stamped", total)
    except Exception:
        log.exception("library_id backfill raised")


def _run_movie_genres_backfill() -> None:
    """Fill genres for TMDB-matched movies that have none. Batched and paced,
    own session, never raises; a rerun saves nothing new (see
    runner.backfill_movie_genres). Does nothing while no TMDB key is set."""
    try:
        from app.services.metadata.runner import backfill_movie_genres
        with db_session() as db:
            filled = backfill_movie_genres(db, pause_sec=MOVIE_GENRES_PAUSE_SEC)
        log.info("movie genres backfill: %d filled", filled)
    except Exception:
        log.exception("movie genres backfill raised")


def trigger_movie_genres_backfill(delay_sec: int = 0) -> None:
    """Queue the movie genres backfill. One job id, so queuing it again (after
    each folder scan, after a TMDB key is saved) never stacks two runs. No-op
    when the scheduler is not running (CLI)."""
    if _scheduler is None:
        return
    _scheduler.add_job(
        _run_movie_genres_backfill,
        id=JOB_MOVIE_GENRES,
        name="fill movie genres from TMDB",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay_sec),
    )


def _run_artist_bios_backfill() -> None:
    """Fill bios for artists that have a saved Wikipedia or Wikidata link and
    no bio. Batched and paced, own session, never raises; a failed lookup is
    left for a later run and a rerun with nothing new changes nothing (see
    runner.backfill_artist_bios)."""
    try:
        from app.services.metadata.runner import backfill_artist_bios
        with db_session() as db:
            filled = backfill_artist_bios(db, pause_sec=ARTIST_BIOS_PAUSE_SEC)
        log.info("artist bios backfill: %d filled", filled)
    except Exception:
        log.exception("artist bios backfill raised")


def trigger_artist_bios_backfill(delay_sec: int = 0) -> None:
    """Queue the artist bios backfill. One job id, so queuing it again (after
    each folder scan) never stacks two runs. No-op when the scheduler is not
    running (CLI)."""
    if _scheduler is None:
        return
    _scheduler.add_job(
        _run_artist_bios_backfill,
        id=JOB_ARTIST_BIOS,
        name="fill artist bios from Wikipedia",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay_sec),
    )


def _run_artist_art_autofill() -> None:
    """Give artists that have no thumb art one from TheAudioDB or Deezer.
    Batched and paced, own session, never raises; a rerun creates nothing new
    (see artist_art_autofill). Skips quietly if a run is already going."""
    if not _artist_art_lock.acquire(blocking=False):
        log.info("artist art auto-fill already running; skipping this one")
        return
    try:
        from app.services.artist_art_autofill import autofill_artist_art
        with db_session() as db:
            filled = autofill_artist_art(db)
        log.info("artist art auto-fill: %d filled", filled)
    except Exception:
        log.exception("artist art auto-fill raised")
    finally:
        _artist_art_lock.release()


def trigger_artist_art_autofill(delay_sec: int = 0) -> None:
    """Queue the artist art auto-fill. One job id, so queuing it again (after
    each music scan and music videos scan) never stacks two runs. No-op when
    the scheduler is not running (CLI)."""
    if _scheduler is None:
        return
    _scheduler.add_job(
        _run_artist_art_autofill,
        id=JOB_ARTIST_ART,
        name="fill missing artist pictures",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay_sec),
    )


def _run_podcast_refresh(ids: Optional[list] = None) -> None:
    """Refresh the feeds of the shows people follow (or just `ids`, the shows an
    OPML import added). Owns its own session and writes `podcast_refresh_status`
    as it goes; never raises. Skips quietly if a refresh is already running."""
    if not _podcast_refresh_lock.acquire(blocking=False):
        log.info("a podcast refresh is already running; skipping this one")
        return
    try:
        from app.services.podcasts import refresh
        db = SessionLocal()
        try:
            stats = refresh.refresh_all(db, only_ids=ids, queue_download=queue_podcast_download)
            log.info("podcast refresh: %d shows, %d new episodes, %d errors",
                     stats.shows, stats.new_episodes, stats.errors)
        finally:
            db.close()
    except Exception:
        log.exception("podcast refresh raised")
    finally:
        _podcast_refresh_lock.release()


def _run_podcast_download(episode_id: uuid.UUID) -> None:
    """Download one episode into the podcasts library. Owns its own session;
    never raises. A failure is logged and left for the person to retry."""
    with _podcast_download_slots:
        db = SessionLocal()
        try:
            from app.models.podcast import PodcastEpisode
            from app.services.podcasts import download
            ep = db.get(PodcastEpisode, episode_id)
            if ep is None:
                return
            nas_auth.ensure_all(db)
            download.download_episode(db, ep)
            db.commit()
        except Exception as exc:
            db.rollback()
            # DownloadError messages are safe to show; anything else is logged in full.
            from app.services.podcasts.download import DownloadError
            if isinstance(exc, DownloadError):
                log.warning("podcast download of %s failed: %s", episode_id, exc)
            else:
                log.exception("podcast download of %s raised", episode_id)
        finally:
            db.close()


def queue_podcast_download(episode_id: uuid.UUID) -> bool:
    """Queue a server download of one episode. One job id per episode, so asking
    twice never downloads it twice at once. False when the scheduler is not
    running (CLI)."""
    if _scheduler is None:
        log.warning("queue_podcast_download called but scheduler not started")
        return False
    _scheduler.add_job(
        _run_podcast_download, args=[episode_id],
        id=f"{JOB_PODCAST_DOWNLOAD}_{episode_id}", replace_existing=True,
    )
    return True


def trigger_podcast_refresh_now(ids: Optional[list] = None) -> None:
    """Refresh podcast feeds now (Admin > Scans > Refresh feeds, or the shows an
    OPML import added). `ids` limits it to those shows; none means every followed
    show. No-op when the scheduler is not running (CLI)."""
    if _scheduler is None:
        log.warning("trigger_podcast_refresh_now called but scheduler not started")
        return
    _scheduler.add_job(
        _run_podcast_refresh, args=[list(ids)] if ids else None,
        id=f"{JOB_PODCAST_REFRESH}_adhoc", replace_existing=True,
    )


def _run_audio_analysis_step() -> None:
    """Analyze ONE un-analyzed track, then reschedule the next step.

    Low-priority, strictly one track at a time: the job finds the first track
    without a stamped analysis row, runs the SHARED analysis engine on it
    (the same `services.audio_analysis` code the `analyze-audio` CLI uses),
    recomputes that track's album gain and similarity edges, commits, and
    queues the next step a short delay later. When nothing is left it stops, so
    an idle library costs nothing. Music passes and track fold commits re-arm it.
    """
    try:
        from app.services import audio_analysis as aa
        with db_session() as db:
            pending = aa.tracks_needing_analysis(db)
            if not pending:
                log.info("audio analysis: nothing to do")
                return
            # `pending` only holds tracks with a ready file. One can still come
            # back `no_file` (its path is outside the library roots); that writes
            # nothing and costs no ffmpeg, so step past it to the next track in
            # the same run instead of retrying it forever. It stays eligible for
            # the next re-arm.
            tid = status = None
            for candidate in pending:
                try:
                    status = aa.analyze_track(db, candidate)
                except Exception:
                    # A crash while analyzing this track counts as one failure against it (see
                    # MAX_ANALYSIS_FAILURES), so a file that always blows up is skipped after three
                    # tries instead of stopping the walk on every re-arm.
                    log.exception("audio analysis: track %s raised", candidate)
                    db.rollback()
                    aa.record_failure(db, candidate)
                    status = aa.STATUS_FAILED
                if status != aa.STATUS_NO_FILE:
                    tid = candidate
                    break
            if tid is None:
                log.info("audio analysis: %d track(s) wait for a readable file",
                         len(pending))
                return
            db.commit()
            if status == aa.STATUS_ANALYZED:
                aa.recompute_album_gains(db, [tid])
                db.commit()
                aa.rebuild_similarity(db, [tid])
                db.commit()
            log.info("audio analysis step: track %s -> %s (%d left)",
                     tid, status, max(0, len(pending) - 1))
    except Exception:
        log.exception("audio analysis step raised")
        return
    # Queue the next track. A short gap keeps the box responsive during a long
    # first-install backfill (the equivalent of the CLI's --throttle).
    _kick_audio_analysis(delay_sec=max(0, settings.audio_analysis_throttle_sec))


def _kick_audio_analysis(delay_sec: int = 0) -> None:
    """Schedule the next audio-analysis step. No-op when not running (CLI)."""
    if _scheduler is None:
        return
    when = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
    _scheduler.add_job(
        _run_audio_analysis_step,
        id=JOB_AUDIO_ANALYSIS,
        name="audio analysis (one track)",
        max_instances=1,       # never run two analysis steps at once
        coalesce=True,
        replace_existing=True,  # a second kick just moves the next run
        next_run_time=when,
    )


def trigger_audio_analysis_now() -> None:
    """Start the automatic audio-analysis walk now. Admin-initiated
    ("Analyze music now"). Idempotent: re-clicking just re-arms the walk."""
    if _scheduler is None:
        log.warning("trigger_audio_analysis_now called but scheduler not started")
        return
    _kick_audio_analysis()


def _run_series_rescan(sonarr_id: int) -> None:
    """Scheduler-invoked wrapper around sync.rescan_series. Owns its own
    session so the API request that triggered it can return 202 without
    waiting on Sonarr's command to finish."""
    try:
        with db_session() as db:
            sync.rescan_series(db, sonarr_id)
    except Exception:
        log.exception("series rescan raised for sonarr_id=%s", sonarr_id)


def start() -> BackgroundScheduler:
    """Start the scheduler if not already running. Idempotent."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    sched = BackgroundScheduler(timezone="UTC")
    # Always registered: folders can be added from Admin > Library folders
    # after start, and a pass with nothing configured does nothing. The
    # heartbeat only asks for a pass; the one worker runs it (no 5-minute *arr
    # job any more: the *arr details are the second stage of every pass).
    sched.add_job(
        _heartbeat,
        trigger=IntervalTrigger(minutes=max(5, settings.folder_scan_interval_minutes)),
        id=JOB_FOLDER_SCAN,
        name="library folder scan",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        # First pass shortly after boot so a fresh install fills up
        # without waiting a full interval.
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    # Retries a worker that died or never started; touches nothing else.
    sched.add_job(
        ensure_worker,
        trigger=IntervalTrigger(seconds=60),
        id=JOB_PASS_WATCHDOG,
        name="library pass worker watchdog",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    # UPDATE_CHECK_ENABLED=false (Setup's "Check GitHub for updates" box left
    # clear) means no scheduled call to GitHub at all. Admin > Updates still
    # checks when an admin clicks Check now.
    if settings.update_check_enabled:
        sched.add_job(
            _run_update_check,
            trigger=IntervalTrigger(days=1, jitter=UPDATE_CHECK_JITTER_SEC),
            id=JOB_UPDATE_CHECK,
            name="check GitHub for a newer F7FIVE0",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
            # First look a few minutes after boot (spread out a little), then daily.
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=300 + random.randint(0, 300)),
        )
    # Watch Together ticker: one 2 s job, one instance at a time. Cheap when no
    # room is open (one indexed query).
    sched.add_job(
        _run_room_tick,
        trigger=IntervalTrigger(seconds=2),
        id=JOB_ROOM_TICK,
        name="watch together ticker",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    # Runs once, a minute after boot, so startup is not delayed. Cheap on every
    # later boot (it only stats files that already have their copies).
    sched.add_job(
        _run_art_copies_backfill,
        id=JOB_ART_COPIES,
        name="build smaller poster copies",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    # One-shot after boot: stamp library_id on media files scanned before
    # libraries existed. Rerunnable; a later boot fills nothing new.
    sched.add_job(
        _run_library_id_backfill,
        id=JOB_LIBRARY_ID_BACKFILL,
        name="stamp media files with their library",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=75),
    )
    # Also once after boot, a bit later than the art job. Folder scans and a
    # saved TMDB key queue it again (same job id, so it never stacks).
    sched.add_job(
        _run_movie_genres_backfill,
        id=JOB_MOVIE_GENRES,
        name="fill movie genres from TMDB",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90),
    )
    # And once more after boot, after the art-copies and genres jobs. Each
    # music and music videos scan queues it again (same job id).
    sched.add_job(
        _run_artist_art_autofill,
        id=JOB_ARTIST_ART,
        name="fill missing artist pictures",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=120),
    )
    # Once after boot, after the other backfills. Each folder scan queues it
    # again (same job id, so it never stacks).
    sched.add_job(
        _run_artist_bios_backfill,
        id=JOB_ARTIST_BIOS,
        name="fill artist bios from Wikipedia",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=150),
    )
    # Podcast feeds: every PODCAST_REFRESH_MINUTES (60 by default, never under 5),
    # first pass a couple of minutes after boot. Only shows somebody follows.
    sched.add_job(
        _run_podcast_refresh,
        trigger=IntervalTrigger(minutes=max(5, settings.podcast_refresh_minutes)),
        id=JOB_PODCAST_REFRESH,
        name="refresh podcast feeds",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=180),
    )
    # Collections sync: once after boot (20 s delay) so TMDB-sourced collection
    # memberships are populated for movies already in the library. Each folder scan
    # and *arr sync queues it again (same job id, never stacks).
    sched.add_job(
        _run_collections_sync,
        id=JOB_COLLECTIONS_SYNC,
        name="sync TMDB collections",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=175),
    )
    # DuckDNS: only when Setup wrote both DUCKDNS_DOMAIN and DUCKDNS_TOKEN into
    # .env (port forwarding with a DuckDNS name). First update shortly after
    # boot, then every 5 minutes.
    if settings.duckdns_domain.strip() and settings.duckdns_token.strip():
        sched.add_job(
            _run_duckdns_refresh,
            trigger=IntervalTrigger(minutes=5),
            id=JOB_DUCKDNS,
            name="refresh the DuckDNS address",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=20),
        )
    sched.start()
    _scheduler = sched
    with _cond:
        global _stop
        _stop = False
    ensure_worker()
    log.info("scheduler started (library pass every %d minutes)",
             max(5, settings.folder_scan_interval_minutes))
    return sched


def shutdown(wait: bool = False) -> None:
    global _scheduler
    if _scheduler is None:
        return
    stop_worker()
    try:
        _scheduler.shutdown(wait=wait)
    except Exception:
        log.exception("scheduler shutdown raised")
    _scheduler = None
    log.info("scheduler stopped")


def _heartbeat() -> None:
    """The scheduled pass: ask for every library, full, and make sure a worker
    exists to run it."""
    request_pass(None, "full")


def folder_scan_schedule() -> tuple[datetime, int] | None:
    """Read the active periodic heartbeat, not a pending request or a retry."""
    sched = _scheduler
    if sched is None or sched.state != STATE_RUNNING:
        return None
    job = sched.get_job(JOB_FOLDER_SCAN)
    if job is None or job.func is not _heartbeat or not isinstance(job.trigger, IntervalTrigger):
        return None
    next_run = job.next_run_time
    if next_run is None:
        return None
    return next_run, int(job.trigger.interval.total_seconds() / 60)


def trigger_full_sync_now() -> None:
    """Ask for a full pass of every library (folder scan, then *arr details)."""
    if _scheduler is None:
        log.warning("trigger_full_sync_now called but scheduler not started")
        return
    request_pass(None, "full")


def trigger_folder_scan_now(only: Optional[list] = None) -> None:
    """Scan the library folders now (after Admin > Library folders changes, or
    from Admin > Scans). `only` names the libraries; none scans them all. It
    only adds to the pending union: nothing is replaced, so two triggers for
    different libraries both run."""
    if _scheduler is None:
        log.warning("trigger_folder_scan_now called but scheduler not started")
        return
    request_pass(list(only) if only else None, "full")


def trigger_arr_sync_now(apps: list) -> None:
    """Get just these *arr apps' details now (Admin > Scans): a details-only
    pass for their libraries. It never starts a folder scan of its own."""
    if _scheduler is None:
        log.warning("trigger_arr_sync_now called but scheduler not started")
        return
    libs = [lib for lib, app in LIBRARY_APP.items() if app in apps]
    if libs:
        request_pass(libs, "details")


def trigger_music_videos_scan_now() -> None:
    """Fire a music-videos filesystem scan immediately. Admin-initiated."""
    if _scheduler is None:
        log.warning("trigger_music_videos_scan_now called but scheduler not started")
        return
    _scheduler.add_job(
        _run_music_videos_scan,
        id=f"{JOB_MUSIC_VIDEOS_SCAN}_adhoc",
        replace_existing=True,
    )


def _run_enrich_movie(movie_id: uuid.UUID) -> None:
    try:
        from app.services.metadata.runner import enrich_movie
        with db_session() as db:
            enrich_movie(db, movie_id)
    except Exception:
        log.exception("enrich_movie raised for movie_id=%s", movie_id)


def _run_enrich_artist(artist_id: uuid.UUID) -> None:
    try:
        from app.services.metadata.runner import enrich_artist
        with db_session() as db:
            enrich_artist(db, artist_id)
    except Exception:
        log.exception("enrich_artist raised for artist_id=%s", artist_id)


def _run_enrich_album(album_id: uuid.UUID) -> None:
    try:
        from app.services.metadata.runner import enrich_album
        with db_session() as db:
            enrich_album(db, album_id)
    except Exception:
        log.exception("enrich_album raised for album_id=%s", album_id)


def schedule_enrich_movie(movie_id: uuid.UUID, delay_sec: float = ENRICH_DELAY_SEC) -> None:
    """Defer an enrich_movie call by `delay_sec` (ENRICH_DELAY_SEC by default).
    Only call it for a row that is already committed. No-op when the scheduler
    isn't running (e.g., during a CLI invocation)."""
    if _scheduler is None:
        return
    when = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
    _scheduler.add_job(
        _run_enrich_movie,
        args=[movie_id],
        id=f"enrich_movie_{movie_id}",
        replace_existing=True,
        next_run_time=when,
    )


def schedule_enrich_artist(artist_id: uuid.UUID, delay_sec: float = ENRICH_DELAY_SEC) -> None:
    if _scheduler is None:
        return
    when = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
    _scheduler.add_job(
        _run_enrich_artist,
        args=[artist_id],
        id=f"enrich_artist_{artist_id}",
        replace_existing=True,
        next_run_time=when,
    )


def schedule_enrich_album(album_id: uuid.UUID, delay_sec: float = ENRICH_DELAY_SEC) -> None:
    if _scheduler is None:
        return
    when = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
    _scheduler.add_job(
        _run_enrich_album,
        args=[album_id],
        id=f"enrich_album_{album_id}",
        replace_existing=True,
        next_run_time=when,
    )


def _run_marker_analysis(series_id: Optional[uuid.UUID], force: bool) -> None:
    """Scheduler-invoked intro/credits analysis. Owns its own session and
    runs one ffmpeg at a time so live streams keep NVENC headroom."""
    try:
        from app.services import markers
        with db_session() as db:
            markers.analyze_episode_files(db, series_id=series_id, force=force)
    except Exception:
        log.exception("marker analysis raised (series_id=%s)", series_id)


def trigger_marker_analysis_now(
    series_id: Optional[uuid.UUID] = None, force: bool = False,
) -> None:
    """Fire an intro/credits analysis pass out of band. Admin-initiated.
    Scoped per series_id so re-triggering one series replaces its job."""
    if _scheduler is None:
        log.warning("trigger_marker_analysis_now called but scheduler not started")
        return
    suffix = str(series_id) if series_id else "all"
    _scheduler.add_job(
        _run_marker_analysis,
        args=[series_id, force],
        id=f"marker_analysis_{suffix}",
        replace_existing=True,
    )


def _run_collections_sync() -> None:
    """Sync TMDB auto-collections from movies that have a tmdb_collection_id."""
    try:
        from app.services.collections import sync_tmdb_collections
        with db_session() as db:
            count = sync_tmdb_collections(db)
        log.info("collections sync: %d rows upserted", count)
    except Exception:
        log.exception("collections sync raised")


def trigger_collections_sync(delay_sec: int = 0) -> None:
    """Queue the TMDB collections sync. One job id so it never stacks."""
    if _scheduler is None:
        return
    _scheduler.add_job(
        _run_collections_sync,
        id=JOB_COLLECTIONS_SYNC,
        name="sync TMDB collections",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay_sec),
    )


def _run_bulk_action_job(action: str, kind: str, ids: list, params: Optional[dict] = None) -> None:
    """Scheduler-invoked bulk action runner."""
    try:
        from app.services.bulk_actions import run_bulk_action
        run_bulk_action(action, kind, [uuid.UUID(str(i)) for i in ids], params)
    except Exception:
        log.exception("bulk action raised (action=%s kind=%s)", action, kind)


def queue_bulk_action(action: str, kind: str, ids: list, params: Optional[dict] = None) -> bool:
    """Queue a bulk action. Returns False when the scheduler is not running."""
    if _scheduler is None:
        return False
    _scheduler.add_job(
        _run_bulk_action_job,
        args=[action, kind, ids, params],
        id=JOB_BULK_ACTION,
        replace_existing=True,
    )
    return True


def _record_preview_abort(db, library_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """A preview that lost the race to a library pass leaves a visible failed
    journal (no items) instead of vanishing after its 202."""
    try:
        from app.models.organizer import OrganizerJournal
        db.add(OrganizerJournal(
            library_id=library_id, state="failed", item_count=0, created_by=user_id,
            error="Preview not started: a library scan was running. Nothing was changed. "
                  "Start it again when the scan has finished.",
        ))
        db.commit()
    except Exception:
        log.exception("could not record the aborted organizer preview")
        db.rollback()


def _run_organizer_preview(library_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Scheduler-invoked preview pass for a library. Writes a journal with
    proposed changes. Does not touch any file on disk."""
    try:
        db = SessionLocal()
        try:
            from app.services import scan_status as ss
            if ss.is_running(db) or ss.arr_is_running(db) or pass_in_progress():
                log.warning("organizer preview aborted: scan running")
                _record_preview_abort(db, library_id, user_id)
                return
            from app.services.organizer import preview
            preview(db, library_id, user_id)
        finally:
            db.close()
    except Exception:
        log.exception("organizer preview raised (library_id=%s)", library_id)


def trigger_organizer_preview(library_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Queue an organizer preview run. No-op when the scheduler is not running."""
    if _scheduler is None:
        log.warning("trigger_organizer_preview called but scheduler not started")
        return
    _scheduler.add_job(
        _run_organizer_preview,
        args=[library_id, user_id],
        id=f"{JOB_ORGANIZER_PREVIEW}_{library_id}",
        replace_existing=True,
    )


def _run_organizer_apply(journal_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Scheduler-invoked apply pass for a journal. Renames files and writes tags."""
    try:
        from app.services.organizer import apply_run
        apply_run(journal_id, user_id)
    except Exception:
        log.exception("organizer apply raised (journal_id=%s)", journal_id)


def trigger_organizer_apply(journal_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Queue an organizer apply run. No-op when the scheduler is not running."""
    if _scheduler is None:
        log.warning("trigger_organizer_apply called but scheduler not started")
        return
    _scheduler.add_job(
        _run_organizer_apply,
        args=[journal_id, user_id],
        id=f"{JOB_ORGANIZER_APPLY}_{journal_id}",
        replace_existing=True,
    )


def _run_organizer_undo(journal_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Scheduler-invoked undo pass for a journal. Reverses renames and retags."""
    try:
        from app.services.organizer import undo_run
        undo_run(journal_id, user_id)
    except Exception:
        log.exception("organizer undo raised (journal_id=%s)", journal_id)


def trigger_organizer_undo(journal_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Queue an organizer undo run. No-op when the scheduler is not running."""
    if _scheduler is None:
        log.warning("trigger_organizer_undo called but scheduler not started")
        return
    _scheduler.add_job(
        _run_organizer_undo,
        args=[journal_id, user_id],
        id=f"{JOB_ORGANIZER_UNDO}_{journal_id}",
        replace_existing=True,
    )


def trigger_series_rescan_now(sonarr_id: int) -> None:
    """Fire a RescanSeries + refresh_series flow for one series. Scoped per
    sonarr_id so simultaneous rescans of different series run in parallel;
    a second click on the same series replaces the in-flight job."""
    if _scheduler is None:
        log.warning("trigger_series_rescan_now called but scheduler not started")
        return
    _scheduler.add_job(
        _run_series_rescan,
        args=[sonarr_id],
        id=f"series_rescan_{sonarr_id}",
        replace_existing=True,
    )
