"""*arr sync service.

Responsibilities:
    - Pull canonical metadata from Radarr / Sonarr / Lidarr.
    - Upsert into movies / series / seasons / episodes / artists / albums /
      tracks / music_videos.
    - Maintain `media_files` rows keyed by (path) unique, with (kind, ref_id)
      pointing at the canonical row.
    - Run ffprobe for new paths, flipping `scan_state` to ready/missing/error.

Two entry points:
    full_sync(db)                — run everything in order. Used by the scheduler.
    refresh_movie/series/artist  — single-record refreshes. Used by webhooks.

All DB work goes through the caller's Session. `full_sync` saves as it goes
(every BATCH_SIZE items, and at least every PROGRESS_EVERY_SEC seconds), the way
the folder scan does, so rows show up in the library while an app syncs and a
failure partway loses only the open batch. The other entry points leave the
commit to the caller. Enrichment jobs are not scheduled while the sync runs: the
ids are collected on `SyncStats` and the caller hands them to
`schedule_pending_enrichment` after its commit, so a job never runs before the
row it enriches is visible.
"""
from __future__ import annotations

import logging
import ntpath
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import scheduler
from app.config import settings
from app.models.art import (
    ArtOverride, ENTITY_ALBUM, ENTITY_ARTIST, ENTITY_MOVIE, ENTITY_SERIES,
    ROLE_BACKDROP, ROLE_COVER, ROLE_POSTER, ROLE_THUMB,
)
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Season, Series
from app.services import arr_library_map, arr_settings, ffprobe, history_keys, metadata_locks
from app.services.credits import resolve_artist
from app.services.arr import LidarrClient, RadarrClient, SonarrClient
from app.services.arr._base import ArrAuthError, ArrClientError, ArrUnreachableError
from app.services.art import download_art_on_sync
from app.services.season_art import apply_sonarr_season_posters
from app.services import media_paths
from app.services.path_map import translate as translate_path


log = logging.getLogger("f7five0.sync")

# RescanSeries is usually a few seconds, but a big folder on a cold NAS can
# take longer. We poll at 1s and give up after this many seconds; the refresh
# still runs so Sonarr catches up on the next tick either way.
_RESCAN_POLL_INTERVAL_SEC = 1.0
_RESCAN_POLL_TIMEOUT_SEC = 60.0
# ManualImport does the actual hashing / moving / file-slot work. Sonarr runs
# it on a single-threaded command queue, and several large files can stack up,
# so we give it more headroom than RescanSeries.
_MANUAL_IMPORT_POLL_TIMEOUT_SEC = 180.0

# `full_sync` commits after this many items of one app (a movie, a series, an
# artist), and writes Admin's progress then. Same size as the folder scan's
# batch. Never more than 50 per commit.
BATCH_SIZE = 25
# A slow item (a big series on a cold NAS) must not leave Admin silent: save and
# report at least this often while an app runs.
PROGRESS_EVERY_SEC = 5.0


@dataclass
class SyncStats:
    movies_upserted: int = 0
    series_upserted: int = 0
    episodes_upserted: int = 0
    artists_upserted: int = 0
    albums_upserted: int = 0
    tracks_upserted: int = 0
    files_upserted: int = 0
    files_probed: int = 0
    # Files that ended this run in the `ready` state (probed now or already ready).
    files_ready: int = 0
    files_missing: int = 0
    files_pruned: int = 0
    # Paths an *arr app reported outside the library folders: never probed,
    # never stored (services/media_paths.py).
    files_refused: int = 0
    # Missing files by the drive letter their stored path starts with ("N:"),
    # so Admin can say the service cannot see a mapped drive (services/path_map).
    missing_drives: dict = field(default_factory=dict)
    errors: int = 0
    # Details-stage matching (spec v2 3.1): records left alone because two
    # candidate rows carry different ids, adopted by title only, ambiguous by
    # title (nothing merged), certain duplicates folded, folds that failed.
    conflicts: int = 0
    conflict_samples: list = field(default_factory=list)
    # Every conflict as one line (the same text as a sample), never cut off: `conflict_samples` keeps its cap of 20
    # for the places that show a few, this list is the complete one. `deferred_items` is the part of it that was
    # deferred because no library could be identified; `alias_refused` counts merge aliases not used because their
    # target is in another library (each one is a line in `conflict_items`).
    conflict_items: list = field(default_factory=list)
    deferred_items: list = field(default_factory=list)
    alias_refused: int = 0
    # The same records as structured items for Admin (`scan_status.arr_set_left_alone`): {app, kind (deferred |
    # refused | alias), item (movie | series | artist | album | track), arr_id, name, paths, why}. Never cut off here;
    # the status keeps the first LEFT_ALONE_CAP and says how many it left out.
    left_alone: list = field(default_factory=list)
    # Apps whose pass ended `done` (not skipped as unreachable or rejected, not failed): only their `left_alone`
    # items say what this pass found, so only they replace the stored list.
    apps_ok: set = field(default_factory=set)
    # Records not matched at all because their library could not be identified in an install with several
    # libraries of that kind (library_scope.resolve_record_library). Also counted in `conflicts`, with a sample.
    unresolved_library: int = 0
    matched_by_name: int = 0
    ambiguous: int = 0
    folded: int = 0
    fold_failed: int = 0
    album_fold_blocked: int = 0
    # App -> the warning sentence of an app whose details were skipped (unreachable or rejected).
    warnings: dict = field(default_factory=dict)
    # Rows to enrich once the caller has committed (see schedule_pending_enrichment).
    pending_movies: list = field(default_factory=list)
    pending_artists: list = field(default_factory=list)
    pending_albums: list = field(default_factory=list)
    # The running app's progress reporter, set by full_sync (None outside it).
    progress: Any = field(default=None, repr=False)

    def log_summary(self) -> None:
        log.info(
            "sync complete: movies=%d series=%d eps=%d artists=%d albums=%d tracks=%d "
            "files=%d probed=%d missing=%d pruned=%d refused=%d errors=%d",
            self.movies_upserted, self.series_upserted, self.episodes_upserted,
            self.artists_upserted, self.albums_upserted, self.tracks_upserted,
            self.files_upserted, self.files_probed, self.files_missing,
            self.files_pruned, self.files_refused, self.errors,
        )
        if self.unresolved_library:
            log.warning(
                "*arr details: %d record(s) deferred, library not identified; first %d: %s "
                "(every one follows, one per line)",
                self.unresolved_library, min(3, len(self.deferred_items)),
                " | ".join(self.deferred_items[:3])[:1500],
            )
        if self.conflict_items:
            log.warning(
                "*arr details: %d record(s) left alone (%d deferred, %d merge alias(es) not used); "
                "each is listed on its own line below, none cut off",
                len(self.conflict_items), self.unresolved_library, self.alias_refused,
            )
            for item in self.conflict_items:
                log.warning("*arr details left alone: %s", item)

    def note_conflict(self, text: str, kind: Optional[str] = None, *, app: Optional[str] = None,
                      item: Optional[str] = None, arr_id: Any = None, name: Any = None,
                      paths: Optional[list] = None, why: Optional[str] = None) -> None:
        """Count one record left alone and keep its line. `kind` is "deferred" (no library could be identified)
        or "alias" (a merge alias into another library was not used); None for the other conflicts, which Admin
        calls "refused". With `app` the record is also kept as a structured item (`left_alone`) with the *arr id,
        the name and the paths it reported, each path once."""
        self.conflicts += 1
        self.conflict_items.append(text)
        if len(self.conflict_samples) < 20:
            self.conflict_samples.append(text)
        if kind == "deferred":
            self.unresolved_library += 1
            self.deferred_items.append(text)
        elif kind == "alias":
            self.alias_refused += 1
        if app is not None:
            shown: list = []
            for p in paths or []:
                if p and p not in shown:
                    shown.append(p)
            self.left_alone.append({
                "app": app, "kind": kind or "refused", "item": item, "arr_id": arr_id,
                "name": None if name is None else str(name), "paths": shown, "why": (why or text)[:1000],
            })


def schedule_pending_enrichment(stats: Optional[SyncStats]) -> None:
    """Queue enrichment for the rows this sync collected. Call it after the
    session that ran the sync has committed. Each id is handed over once."""
    if stats is None:
        return
    movies, artists, albums = stats.pending_movies, stats.pending_artists, stats.pending_albums
    stats.pending_movies, stats.pending_artists, stats.pending_albums = [], [], []
    for ids, schedule in (
        (movies, scheduler.schedule_enrich_movie),
        (artists, scheduler.schedule_enrich_artist),
        (albums, scheduler.schedule_enrich_album),
    ):
        for item_id in ids:
            try:
                schedule(item_id)
            except Exception:
                log.exception("could not schedule enrichment for %s", item_id)


# ---------------------------------------------------------------------------
# Full sync
# ---------------------------------------------------------------------------
def _synced_count(app: str, stats: SyncStats) -> int:
    """The items an app has brought in so far: movies, series, artists."""
    return {
        "radarr": stats.movies_upserted,
        "sonarr": stats.series_upserted,
        "lidarr": stats.artists_upserted,
    }[app]


_DRIVE_RE = re.compile(r"^([A-Za-z]:)[\\/]")


def drive_of(path: str) -> Optional[str]:
    """"N:" for a path that starts with a drive letter, else None."""
    m = _DRIVE_RE.match(path or "")
    return m.group(1).upper() if m else None


def _drive_visible(drive: str) -> bool:
    """Whether this process can open the drive's root. A drive mapped only in
    someone's Windows login is not there for a service running as LocalSystem."""
    try:
        return os.path.isdir(drive + "\\")
    except OSError:
        return False


class _AppProgress:
    """Saves and reports one app's sync as it goes.

    The app's loop calls `begin(total)` once it knows how many items it has,
    then `item_done()` after each one. Every BATCH_SIZE items (or
    PROGRESS_EVERY_SEC seconds) it commits the session and then reports, so what
    Admin shows is never ahead of what the library holds. `rollback()` drops
    the open batch after a failure and says how far the saved part got."""

    def __init__(self, db: Session, stats: SyncStats, app: str, on_progress) -> None:
        self.db = db
        self.stats = stats
        self.app = app
        self.on_progress = on_progress
        self.total = 0
        self.done = 0
        self._last = time.monotonic()
        self._base = self._tally()
        self._saved = self.counts(0)
        self._marks = self._pending_marks()
        self.tracks_folded = False

    def _tally(self) -> dict:
        s = self.stats
        return {
            "synced": _synced_count(self.app, s), "errors": s.errors, "ready": s.files_ready,
            "missing": s.files_missing, "refused": s.files_refused,
            "drives": dict(s.missing_drives),
        }

    def counts(self, done: int) -> dict:
        """What has happened since this app started, with `done` items saved.
        `missing_drive` / `missing_drive_count` name the drive letter most of the
        missing files are on, when it is at least half of them."""
        now = self._tally()
        out = {k: now[k] - self._base[k] for k in now if k != "drives"}
        drives = {
            d: n - self._base["drives"].get(d, 0)
            for d, n in now["drives"].items() if n - self._base["drives"].get(d, 0) > 0
        }
        out.update(done=done, total=max(self.total, done))
        if drives:
            drive, n = max(drives.items(), key=lambda kv: kv[1])
            if n * 2 >= out["missing"]:
                out.update(missing_drive=drive, missing_drive_count=n)
        return out

    def _pending_marks(self) -> tuple:
        s = self.stats
        return (len(s.pending_movies), len(s.pending_artists), len(s.pending_albums))

    def _report(self, state: str, counts: dict, error: Optional[str] = None) -> None:
        if self.on_progress is not None:
            self.on_progress(self.app, state, counts["synced"], counts["errors"], error, counts)

    def begin(self, total: int) -> None:
        self.total = total
        self._report("running", self.counts(0))

    def item_done(self) -> None:
        self.done += 1
        if self.done % BATCH_SIZE == 0 or time.monotonic() - self._last >= PROGRESS_EVERY_SEC:
            self.save()

    def _commit(self) -> None:
        self.db.commit()
        if self.tracks_folded:
            self.tracks_folded = False
            from app.scheduler import _kick_audio_analysis

            try:
                _kick_audio_analysis()
            except Exception:
                # The fold is already durable. Don't report its batch as rolled
                # back if scheduling fails; the music pass also kicks at its tail.
                log.exception("could not re-arm audio analysis after a music fold commit")

    def save(self) -> None:
        self._commit()
        self._last = time.monotonic()
        self._saved = self.counts(self.done)
        self._marks = self._pending_marks()
        self._report("running", self._saved)

    def finish(self) -> dict:
        """The app ran to the end: commit the last batch and return its counts."""
        self._commit()
        self.total = max(self.total, self.done)
        return self.counts(self.done)

    def rollback(self, *, warning: bool = False) -> dict:
        """The app failed: drop the open batch and return what was saved.
        A warning (the app went away, spec v2 5.4) is not an error of ours: no error is counted."""
        self.db.rollback()
        self.tracks_folded = False
        s = self.stats
        del s.pending_movies[self._marks[0]:]
        del s.pending_artists[self._marks[1]:]
        del s.pending_albums[self._marks[2]:]
        counts = dict(self._saved)
        if not warning:
            counts["errors"] += 1
        counts["total"] = max(self.total, counts["done"])
        return counts


def _tick(stats: SyncStats) -> None:
    """One item of the running app is done (no-op outside full_sync)."""
    if stats.progress is not None:
        stats.progress.item_done()


def _begin_app(stats: SyncStats, total: int) -> None:
    if stats.progress is not None:
        stats.progress.begin(total)


def full_sync(
    db: Session,
    only: Optional[list] = None,
    on_progress: Optional[Callable[..., None]] = None,
    *,
    refresh: Optional[dict[str, set[int]]] = None,
) -> SyncStats:
    """Run a full pass across the *arr services. Returns aggregate stats.

    Each app saves as it goes: the session is committed every BATCH_SIZE items
    (see _AppProgress), so rows show up while it runs. If an app raises, its open
    batch is rolled back, the batches before it stay, and the next app still
    runs (a failure in one, e.g. Sonarr, does not stop the others).

    `only` limits the pass to the named apps (still skipping any that has no
    key). Apps in `refresh` fetch only the given IDs. `on_progress` is told when
    each app starts ("running"), after every saved batch, and when it ends
    ("done" or "failed"), for Admin's status. `counts` has done, total, ready,
    missing, refused and errors; `done` is the items saved.
    """
    stats = SyncStats()
    for label, runner in (
        ("radarr", _run_radarr),
        ("sonarr", _run_sonarr),
        ("lidarr", _run_lidarr),
    ):
        if only is not None and label not in only:
            continue
        if not arr_settings.configured(label):
            continue
        progress = _AppProgress(db, stats, label, on_progress)
        stats.progress = progress
        if on_progress is not None:
            on_progress(label, "running", 0, 0, None, progress.counts(0))
        error = None
        warning = None
        state = "done"
        try:
            if refresh and label in refresh:
                runner(db, stats, ids=sorted(refresh[label]))
            else:
                runner(db, stats)
            counts = progress.finish()
        except Exception as exc:
            reach = _reachability(exc)
            if reach is not None:
                # The app went away or refused the key: a warning, never a red error (spec v2 5.4).
                counts = progress.rollback(warning=True)
                state, warning = reach, _warning_sentence(label, reach, counts, listed=progress.total > 0)
                stats.warnings[label] = warning
                log.warning("%s details skipped: %s (%s)", label, warning, exc)
            else:
                log.exception("%s sync failed", label)
                stats.errors += 1
                error = f"{label} sync failed: {exc}"
                state = "failed"
                counts = progress.rollback()
        finally:
            stats.progress = None
        if state == "done":
            stats.apps_ok.add(label)
        if on_progress is not None:
            if warning is not None:
                on_progress(label, state, counts["synced"], counts["errors"], None, counts, warning=warning)
            else:
                on_progress(label, state, counts["synced"], counts["errors"], error, counts)
    stats.log_summary()
    return stats


_APP_NAMES = {"radarr": "Radarr", "sonarr": "Sonarr", "lidarr": "Lidarr"}
_APP_ITEMS = {"radarr": "movies", "sonarr": "series", "lidarr": "artists"}
PROBE_TIMEOUT = 5.0


def _reachability(exc: BaseException) -> Optional[str]:
    """`rejected` for a refused key, `unreachable` for an app that does not answer, answers 5xx, or
    answers something that is not an *arr API; None for anything of our own (a database error, a bug)."""
    if isinstance(exc, ArrAuthError):
        return "rejected"
    if isinstance(exc, ArrClientError):  # includes ArrUnreachableError and the odd 4xx / not-JSON answer
        return "unreachable"
    return None


def _warning_sentence(label: str, state: str, counts: dict, *, listed: bool) -> str:
    """The exact sentence, built here so the app and the web agree (spec v2 5.4)."""
    name = _APP_NAMES[label]
    if state == "rejected":
        return f"Folder scan done; {name} rejected the API key, details skipped."
    if listed:
        return (f"Folder scan done; {name} stopped answering after {counts['done']} of {counts['total']} "
                f"{_APP_ITEMS[label]}, the rest of its details were skipped.")
    return f"Folder scan done; {name} unreachable, details skipped."


def _run_radarr(db: Session, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    with RadarrClient(*arr_settings.creds("radarr")) as rc:
        rc.probe(PROBE_TIMEOUT)
        _sync_radarr(db, rc, stats, ids=ids)


def _run_sonarr(db: Session, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    with SonarrClient(*arr_settings.creds("sonarr")) as sc:
        sc.probe(PROBE_TIMEOUT)
        _sync_sonarr(db, sc, stats, ids=ids)


def _run_lidarr(db: Session, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    with LidarrClient(*arr_settings.creds("lidarr")) as lc:
        lc.probe(PROBE_TIMEOUT)
        _sync_lidarr(db, lc, stats, ids=ids)


# ---------------------------------------------------------------------------
# Radarr
# ---------------------------------------------------------------------------
def _resolve_requests(db: Session, kind: str, external_id) -> None:
    """Flip approved requests for this item to available once it syncs in.

    Keyed on (kind, external_id): external_id is the TMDB id for movies and
    the TVDB id for series, matched as a string. Only approved rows advance;
    pending rows still wait for an admin and denied rows stay denied.
    Stamps resolved_at. No-op when nothing matches."""
    from datetime import datetime, timezone

    from app.models.request import Request, STATUS_APPROVED, STATUS_AVAILABLE
    from app.services import request_notifications

    rows = db.query(Request).filter(
        Request.kind == kind,
        Request.external_id == str(external_id),
        Request.status == STATUS_APPROVED,
    ).all()
    for req in rows:
        req.status = STATUS_AVAILABLE
        req.resolved_at = datetime.now(timezone.utc)
        request_notifications.notify_available(db, req)


def _series_has_files(episodes: list, files_by_id: dict) -> bool:
    """True when Sonarr reports at least one episode with a file on disk (hasFile and an
    episode file it also lists). A request names a whole series, so one playable episode
    makes it available; a series with metadata only does not."""
    for ep in episodes:
        file_id = ep.get("episodeFileId") or 0
        if ep.get("hasFile") and file_id and file_id in files_by_id:
            return True
    return False


def _resolve_series_requests(db: Session, series_payload: dict, episodes: list, files_by_id: dict) -> None:
    tvdb_id = _nullify_sentinel(series_payload.get("tvdbId"))
    if tvdb_id is not None and _series_has_files(episodes, files_by_id):
        _resolve_requests(db, "series", tvdb_id)


def _sync_radarr(db: Session, rc: RadarrClient, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    if ids is None:
        movies = rc.list_movies()
        _begin_app(stats, len(movies))
    else:
        movies = (rc.get_movie(arr_id) for arr_id in ids)
        _begin_app(stats, len(ids))
    for payload in movies:
        _upsert_movie(db, payload, stats, throttle=True)
        _tick(stats)
    db.flush()


def _id_free(db: Session, model, field_name: str, value, row) -> bool:
    """True when no OTHER row of `model` holds this unique external id. A row of another library may own it
    (library_scope): this row then stays without it instead of breaking the unique index."""
    return db.scalar(select(model.id).where(
        getattr(model, field_name) == value, model.id != row.id).limit(1)) is None


def _owns_file(db: Session, track_id) -> bool:
    """True when a `media_files` row (the folder scan's) belongs to this track."""
    return db.scalar(select(MediaFile.id).where(
        MediaFile.kind == MediaKind.track, MediaFile.ref_id == track_id).limit(1)) is not None


def _reported_paths(payload: dict, paths: Optional[list] = None) -> list:
    """Keep both supplied file paths and the paths the *arr item itself reports."""
    movie_file = payload.get("movieFile") or {}
    return [*(paths or []), movie_file.get("path"), payload.get("path"), payload.get("rootFolderPath")]


def _movie_conflict(db: Session, stats: SyncStats, payload: dict, why: str, kind: Optional[str] = None,
                    paths: Optional[list] = None) -> None:
    stats.note_conflict(f"Radarr movie {payload.get('id')} ({payload.get('title')!r}): {why}", kind,
                        app="radarr", item="movie", arr_id=payload.get("id"), name=payload.get("title"),
                        paths=_reported_paths(payload, paths), why=why)


def _match_movie(
    db: Session, payload: dict[str, Any], stats: SyncStats,
    radarr_id, tmdb_id, imdb_id,
) -> tuple[Optional[Movie], bool]:
    """Find the row this Radarr record belongs to. Returns (row, refused):
    `row` is the row to adopt or update (None means create a new file-less
    one); `refused` means leave everything alone (a conflict was counted).

    Collects EVERY candidate before choosing (spec v2 3.1): rows that already
    carry this Radarr id (I), rows that own a file at a path Radarr reports
    (P), rows with an external id of this record (X). One row is adopted.
    Several rows linked by id or path and not contradicting each other are
    certain duplicates and are folded; rows with different non-null ids of the
    same kind are different items and are never merged.
    """
    from app.services import fold, library_scope, movie_versions, path_key

    found: dict = {}

    def add(m: Optional[Movie]) -> None:
        if m is not None:
            found.setdefault(m.id, m)

    mf = payload.get("movieFile") or {}
    paths = [mf["path"]] if mf.get("path") else []
    # The record's library (library_scope): only rows of that library are candidates, the row that carries this
    # Radarr id included. That id is unique, so a row of another library that holds it cannot be adopted (it
    # would be that library's entry) and cannot be left beside a new row: the record is refused and counted.
    # With no known library nothing is limited, as before.
    # With several movie libraries and none identifiable, the record is deferred: not matched at all (no details,
    # no fold, no new row), counted and reported with the path that did not map. The next sync retries it.
    library, unresolved = library_scope.resolve_record_library(
        db, "radarr", [*paths, payload.get("path"), payload.get("rootFolderPath")])
    if unresolved:
        _movie_conflict(db, stats, payload, unresolved, kind="deferred",
                        paths=[*paths, payload.get("path"), payload.get("rootFolderPath")])
        return None, True

    if radarr_id is not None:
        holder = db.scalar(select(Movie).where(Movie.radarr_id == radarr_id))
        if holder is not None:
            if not library_scope.present_in(library_scope.movie_libs(db, holder.id), library):
                _movie_conflict(db, stats, payload, "the Radarr id is held by a row whose files are in another library")
                return None, True
            add(holder)
    for owner in path_key.owner_rows(db, MediaKind.movie, paths):
        if library_scope.owner_in_library(owner, library):
            add(db.get(Movie, owner.ref_id))
    for field_name, value in (("tmdb_id", tmdb_id), ("imdb_id", imdb_id)):
        if value is not None:
            m = db.scalar(select(Movie).where(getattr(Movie, field_name) == value))
            if m is not None and (m.id in found or library_scope.present_in(library_scope.movie_libs(db, m.id), library)):
                add(m)
    rows = list(found.values())

    if not rows:
        # Title and year, only against rows no *arr app has claimed and that hold no file in another library
        # (spec v2 3.1). One hit is adopted (counted apart); several are ambiguous and nothing is merged.
        title, year = payload.get("title"), payload.get("year")
        if title and year:
            norm = movie_versions._normalize_title(title)
            hits = [m for m in db.scalars(
                select(Movie).where(Movie.radarr_id.is_(None), Movie.year == year)
            ).all() if movie_versions._normalize_title(m.title or "") == norm
                and not (tmdb_id is not None and m.tmdb_id is not None and m.tmdb_id != tmdb_id)
                and not (imdb_id is not None and m.imdb_id is not None and m.imdb_id != imdb_id)
                and library_scope.only_in(library_scope.movie_libs(db, m.id), library)]
            if len(hits) == 1:
                stats.matched_by_name += 1
                return hits[0], False
            if len(hits) > 1:
                stats.ambiguous += 1
        return None, False

    # Contradiction: two different ids of the same kind among the candidates
    # (or between a candidate and this record) mean two different films.
    for field_name, mine in (("radarr_id", radarr_id), ("tmdb_id", tmdb_id), ("imdb_id", imdb_id)):
        values = {getattr(m, field_name) for m in rows if getattr(m, field_name) is not None}
        if mine is not None:
            values.add(mine)
        if len(values) > 1:
            _movie_conflict(db, stats, payload, f"candidates disagree on {field_name}")
            return None, True

    if len(rows) == 1:
        return rows[0], False

    # Certain duplicates: fold the others into the best-ranked one, inside a
    # savepoint so a failure leaves both rows as they were.
    rows.sort(key=movie_versions._rank)
    survivor = rows[0]
    try:
        with db.begin_nested():
            for loser in rows[1:]:
                movie_versions._fold(db, survivor, loser)
                stats.folded += 1
    except fold.CrossLibraryFold:
        _movie_conflict(db, stats, payload, "candidates hold files in different libraries")
        return None, True
    except Exception:
        log.exception("could not fold duplicate movies for radarr id %s", radarr_id)
        stats.fold_failed += 1
        return None, True
    return survivor, False


def _upsert_movie(
    db: Session, payload: dict[str, Any], stats: SyncStats, *, throttle: bool = False,
) -> Optional[Movie]:
    """Layer one Radarr record's details onto a movie row. Never touches
    `media_files`: the folder scan owns what exists on disk (spec section 3).
    Returns None when the record is left alone (an id conflict)."""
    radarr_id = payload.get("id")
    # Radarr sends 0 / "" when a metadata id is unknown. Coerce to None so
    # many unmapped rows don't collide on the UNIQUE index AND so the id
    # lookups below never match them.
    tmdb_id = _nullify_sentinel(payload.get("tmdbId"))
    imdb_id = _nullify_sentinel(payload.get("imdbId"))

    movie, refused = _match_movie(db, payload, stats, radarr_id, tmdb_id, imdb_id)
    if refused:
        return None
    if movie is None:
        movie = Movie()
        db.add(movie)

    # Never overwrite a different id and never null one the row has. An external id another row holds stays
    # there (it is unique): that row belongs to another library or was refused above.
    if radarr_id is not None:
        movie.radarr_id = radarr_id
    if tmdb_id is not None and movie.tmdb_id is None and _id_free(db, Movie, "tmdb_id", tmdb_id, movie):
        movie.tmdb_id = tmdb_id
    if imdb_id is not None and movie.imdb_id is None and _id_free(db, Movie, "imdb_id", imdb_id, movie):
        movie.imdb_id = imdb_id
    locked = metadata_locks.locked_fields(db, "movie", movie.id)
    if "title" not in locked:
        movie.title = payload.get("title") or movie.title or "Untitled"
    if "year" not in locked:
        movie.year = payload.get("year")
    if "overview" not in locked:
        movie.overview = payload.get("overview")
    if "runtime_min" not in locked:
        movie.runtime_min = payload.get("runtime")
    if "genres" not in locked:
        movie.genres = payload.get("genres")

    images = payload.get("images") or []

    # A path on a drive letter this process cannot open, that no scanned file
    # owns: the Scans row hints at a missing path mapping. Nothing about the
    # file is stored (the folder scan owns files).
    mf_path = (payload.get("movieFile") or {}).get("path")
    if mf_path:
        drive = drive_of(mf_path)
        if drive and not _drive_visible(drive):
            from app.services import path_key
            if not path_key.owner_rows(db, MediaKind.movie, [mf_path]):
                stats.missing_drives[drive] = stats.missing_drives.get(drive, 0) + 1

    added = payload.get("added")
    if added:
        movie.added_at = _parse_iso(added)

    db.flush()  # populate movie.id
    stats.movies_upserted += 1
    # Only a movie Radarr holds a file for is available: a record added with no download yet
    # (hasFile false) must not tell the requester it is ready or clear the stuck flag.
    if tmdb_id is not None and payload.get("hasFile"):
        _resolve_requests(db, "movie", tmdb_id)
    stats.pending_movies.append(movie.id)

    _throttle_after(
        download_art_on_sync(
            db,
            entity_kind=ENTITY_MOVIE, entity_id=movie.id, role=ROLE_POSTER,
            images=images, cover_type="poster", source_kind="radarr",
            arr_base_url=arr_settings.url("radarr"), arr_api_key=arr_settings.api_key("radarr"),
        ),
        throttle=throttle,
    )
    backdrop = download_art_on_sync(
        db,
        entity_kind=ENTITY_MOVIE, entity_id=movie.id, role=ROLE_BACKDROP,
        images=images, cover_type="fanart", source_kind="radarr",
        arr_base_url=arr_settings.url("radarr"),
    )
    if backdrop is None:
        backdrop = download_art_on_sync(
            db,
            entity_kind=ENTITY_MOVIE, entity_id=movie.id, role=ROLE_BACKDROP,
            images=images, cover_type="banner", source_kind="radarr",
            arr_base_url=arr_settings.url("radarr"), arr_api_key=arr_settings.api_key("radarr"),
        )
    _throttle_after(backdrop, throttle=throttle)
    return movie


# ---------------------------------------------------------------------------
# Sonarr
# ---------------------------------------------------------------------------
def _sync_sonarr(db: Session, sc: SonarrClient, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    if ids is None:
        series_list = sc.list_series()
        _begin_app(stats, len(series_list))
    else:
        series_list = (sc.get_series(arr_id) for arr_id in ids)
        _begin_app(stats, len(ids))
    for s_payload in series_list:
        sonarr_series_id = s_payload.get("id")
        if sonarr_series_id is None:
            _upsert_series(db, s_payload, stats, throttle=True)
            _tick(stats)
            continue
        episodes = sc.list_episodes(sonarr_series_id)
        episode_files = sc.list_episode_files(sonarr_series_id)
        files_by_id = {f["id"]: f for f in episode_files}
        # The paths Sonarr reports are how a scan row that owns those files is found (spec v2 3.1).
        series = _upsert_series(
            db, s_payload, stats, throttle=True,
            paths=[f["path"] for f in episode_files if f.get("path")],
        )
        if series is None:  # left alone: two rows disagreed on an id
            _tick(stats)
            continue

        # Ensure every needed season row exists
        season_cache: dict[int, Season] = {
            s.season_number: s for s in series.seasons
        }
        for ep_payload in episodes:
            season_num = ep_payload.get("seasonNumber")
            if season_num is None:
                continue
            season = season_cache.get(season_num)
            if season is None:
                season = Season(
                    series_id=series.id, season_number=season_num,
                )
                db.add(season)
                season_cache[season_num] = season
                db.flush()
            _upsert_episode(db, series, ep_payload, files_by_id, stats)
        db.flush()
        _resolve_series_requests(db, s_payload, episodes, files_by_id)
        # Season thumbs on the show page: Sonarr's own season images, once
        # the season rows exist. Admin and folder art are kept.
        apply_sonarr_season_posters(
            db, series, s_payload.get("seasons"),
            arr_base_url=arr_settings.url("sonarr"), arr_api_key=arr_settings.api_key("sonarr"),
        )
        _tick(stats)


def _series_conflict(stats: SyncStats, payload: dict, why: str, kind: Optional[str] = None,
                     paths: Optional[list] = None) -> None:
    stats.note_conflict(f"Sonarr series {payload.get('id')} ({payload.get('title')!r}): {why}", kind,
                        app="sonarr", item="series", arr_id=payload.get("id"), name=payload.get("title"),
                        paths=_reported_paths(payload, paths), why=why)


def _match_series(
    db: Session, payload: dict[str, Any], stats: SyncStats,
    sonarr_id, tvdb_id, tmdb_id, paths: list[str],
) -> tuple[Optional[Series], bool]:
    """Series twin of `_match_movie` (spec v2 3.1): collect every candidate by Sonarr id (I),
    by the series that owns an episode file at a reported path (P) and by external id (X),
    then adopt one, fold certain duplicates, or leave two different series alone."""
    from app.services import fold, library_scope, movie_versions, path_key

    found: dict = {}

    def add(s: Optional[Series]) -> None:
        if s is not None:
            found.setdefault(s.id, s)

    # The record's library, from the files and folders Sonarr reports (library_scope). Paths come first: the
    # series that owns an episode file at a reported path, in that library, anchors the match; a row found only
    # by an id or a title counts when it is present in the same library.
    library, unresolved = library_scope.resolve_record_library(
        db, "sonarr", [*paths, payload.get("path"), payload.get("rootFolderPath")])
    if unresolved:  # several TV libraries and none identifiable: deferred, nothing matched (see _match_movie)
        _series_conflict(stats, payload, unresolved, kind="deferred",
                         paths=[*paths, payload.get("path"), payload.get("rootFolderPath")])
        return None, True

    # A series whose files already sit in two libraries is never used (library_scope): it is reported, once per
    # record, and the record meets only rows of its own library. The Sonarr id is unique, so a row that holds it
    # and is not this library's alone cannot be adopted nor left beside a new row: the record is refused.
    noted: set = set()

    def usable(s: Optional[Series], by_id: bool = False) -> bool:
        if s is None or library is None:
            return s is not None
        libs = library_scope.series_libs(db, s.id)
        if library_scope.spans(libs) and s.id not in noted:
            noted.add(s.id)
            _series_conflict(stats, payload, library_scope.shared_why(db, "series", s.id, s.title, libs), paths=paths)
        return not library_scope.spans(libs) and (library_scope.only_in(libs, library) if by_id else True)

    if sonarr_id is not None:
        holder = db.scalar(select(Series).where(Series.sonarr_id == sonarr_id))
        if holder is not None:
            if not usable(holder, by_id=True):
                if holder.id not in noted:
                    _series_conflict(stats, payload, "the Sonarr id is held by a row whose files are in another library", paths=paths)
                return None, True
            add(holder)
    for owner in path_key.owner_rows(db, MediaKind.episode, paths):
        if not library_scope.owner_in_library(owner, library):
            continue
        ep = db.get(Episode, owner.ref_id)
        if ep is not None and usable(db.get(Series, ep.series_id)):
            add(db.get(Series, ep.series_id))
    if not paths and library is not None:
        # No episode file reported (a file-less Sonarr series): the series folder it reports is how a scan
        # series is found. Only episode files stamped with this very library count, and only when they all
        # belong to one series; several owners are ambiguous and decide nothing.
        owners = {
            ep.series_id for ep in (
                db.get(Episode, o.ref_id)
                for o in path_key.owner_rows_under(db, MediaKind.episode, payload.get("path"))
                if o.library_id == library
            ) if ep is not None
        }
        if len(owners) == 1:
            only = db.get(Series, next(iter(owners)))
            if usable(only):
                add(only)
        elif len(owners) > 1:
            stats.ambiguous += 1
    for field_name, value in (("tvdb_id", tvdb_id), ("tmdb_id", tmdb_id)):
        if value is not None:
            s = db.scalar(select(Series).where(getattr(Series, field_name) == value))
            if s is not None and (s.id in found or (usable(s) and library_scope.present_in(library_scope.series_libs(db, s.id), library))):
                add(s)
    rows = list(found.values())

    if not rows:
        title = payload.get("title")
        if title:
            norm = movie_versions._normalize_title(title)
            hits = [s for s in db.scalars(select(Series).where(Series.sonarr_id.is_(None))).all()
                    if movie_versions._normalize_title(s.title or "") == norm
                    and not (tvdb_id is not None and s.tvdb_id is not None and s.tvdb_id != tvdb_id)
                    and not (tmdb_id is not None and s.tmdb_id is not None and s.tmdb_id != tmdb_id)
                    and usable(s)
                    and library_scope.only_in(library_scope.series_libs(db, s.id), library)]
            if len(hits) == 1:
                stats.matched_by_name += 1
                return hits[0], False
            if len(hits) > 1:
                stats.ambiguous += 1
        return None, False

    for field_name, mine in (("sonarr_id", sonarr_id), ("tvdb_id", tvdb_id), ("tmdb_id", tmdb_id)):
        values = {getattr(s, field_name) for s in rows if getattr(s, field_name) is not None}
        if mine is not None:
            values.add(mine)
        if len(values) > 1:
            _series_conflict(stats, payload, f"candidates disagree on {field_name}", paths=paths)
            return None, True

    if len(rows) == 1:
        return rows[0], False

    rows.sort(key=lambda s: fold.series_rank(db, s))
    survivor = rows[0]
    try:
        with db.begin_nested():
            for loser in rows[1:]:
                fold.fold_series(db, survivor, loser)
                stats.folded += 1
    except fold.CrossLibraryFold:
        _series_conflict(stats, payload, "candidates hold files in different libraries", paths=paths)
        return None, True
    except Exception:
        log.exception("could not fold duplicate series for sonarr id %s", sonarr_id)
        stats.fold_failed += 1
        return None, True
    return db.get(Series, survivor.id), False


def _upsert_series(
    db: Session, payload: dict[str, Any], stats: SyncStats, *, throttle: bool = False,
    paths: Optional[list[str]] = None,
) -> Optional[Series]:
    """Layer one Sonarr series' details onto a row. Never touches `media_files`.
    Returns None when the record is left alone (an id conflict)."""
    sonarr_id = payload.get("id")
    # Sonarr sends 0 when a metadata id is unknown. Same reasoning as movies.
    tvdb_id = _nullify_sentinel(payload.get("tvdbId"))
    tmdb_id = _nullify_sentinel(payload.get("tmdbId"))

    series, refused = _match_series(db, payload, stats, sonarr_id, tvdb_id, tmdb_id, paths or [])
    if refused:
        return None
    if series is None:
        series = Series()
        db.add(series)

    # Never overwrite a different id and never null one the row has.
    if sonarr_id is not None:
        series.sonarr_id = sonarr_id
    if tvdb_id is not None and series.tvdb_id is None and _id_free(db, Series, "tvdb_id", tvdb_id, series):
        series.tvdb_id = tvdb_id
    if tmdb_id is not None and series.tmdb_id is None and _id_free(db, Series, "tmdb_id", tmdb_id, series):
        series.tmdb_id = tmdb_id
    locked = metadata_locks.locked_fields(db, "series", series.id)
    if "title" not in locked:
        series.title = payload.get("title") or series.title or "Untitled"
    if "overview" not in locked:
        series.overview = payload.get("overview")

    images = payload.get("images") or []

    first_aired = payload.get("firstAired")
    if first_aired and "first_aired" not in locked:
        series.first_aired = _parse_iso(first_aired).date() if "T" in first_aired else _parse_iso(first_aired + "T00:00:00Z").date()

    added = payload.get("added")
    if added:
        series.added_at = _parse_iso(added)

    db.flush()
    stats.series_upserted += 1

    _throttle_after(
        download_art_on_sync(
            db,
            entity_kind=ENTITY_SERIES, entity_id=series.id, role=ROLE_POSTER,
            images=images, cover_type="poster", source_kind="sonarr",
            arr_base_url=arr_settings.url("sonarr"), arr_api_key=arr_settings.api_key("sonarr"),
        ),
        throttle=throttle,
    )
    backdrop = download_art_on_sync(
        db,
        entity_kind=ENTITY_SERIES, entity_id=series.id, role=ROLE_BACKDROP,
        images=images, cover_type="fanart", source_kind="sonarr",
        arr_base_url=arr_settings.url("sonarr"),
    )
    if backdrop is None:
        backdrop = download_art_on_sync(
            db,
            entity_kind=ENTITY_SERIES, entity_id=series.id, role=ROLE_BACKDROP,
            images=images, cover_type="banner", source_kind="sonarr",
            arr_base_url=arr_settings.url("sonarr"), arr_api_key=arr_settings.api_key("sonarr"),
        )
    _throttle_after(backdrop, throttle=throttle)
    return series


def _upsert_episode(
    db: Session,
    series: Series,
    payload: dict[str, Any],
    files_by_id: dict[int, dict[str, Any]],
    stats: SyncStats,
) -> Optional[Episode]:
    season_num = payload.get("seasonNumber")
    ep_num = payload.get("episodeNumber")
    if season_num is None or ep_num is None:
        return None

    episode = db.scalar(
        select(Episode).where(
            Episode.series_id == series.id,
            Episode.season_number == season_num,
            Episode.episode_number == ep_num,
        )
    )
    if episode is None:
        episode = Episode(
            series_id=series.id,
            season_number=season_num,
            episode_number=ep_num,
        )
        db.add(episode)

    locked = metadata_locks.locked_fields(db, "episode", episode.id)
    if "title" not in locked:
        episode.title = payload.get("title")
    if "overview" not in locked:
        episode.overview = payload.get("overview")
    if payload.get("tvdbId") and episode.tvdb_id is None and _id_free(db, Episode, "tvdb_id", payload.get("tvdbId"), episode):
        episode.tvdb_id = payload.get("tvdbId")
    air = payload.get("airDateUtc") or payload.get("airDate")
    if air and "air_date" not in locked:
        try:
            episode.air_date = _parse_iso(air).date() if "T" in air else _parse_iso(air + "T00:00:00Z").date()
        except ValueError:
            pass

    db.flush()
    stats.episodes_upserted += 1

    # Details only: the folder scan owns the files (spec section 3). A path on a drive letter this
    # process cannot open, that no scanned file owns, hints at a missing path mapping.
    ep_file_id = payload.get("episodeFileId") or 0
    if payload.get("hasFile") and ep_file_id and ep_file_id in files_by_id:
        path = files_by_id[ep_file_id].get("path")
        if path:
            drive = drive_of(path)
            if drive and not _drive_visible(drive):
                from app.services import path_key
                if not path_key.owner_rows(db, MediaKind.episode, [path]):
                    stats.missing_drives[drive] = stats.missing_drives.get(drive, 0) + 1

    return episode


# ---------------------------------------------------------------------------
# Lidarr
# ---------------------------------------------------------------------------
def _sync_lidarr(db: Session, lc: LidarrClient, stats: SyncStats, *, ids: Optional[list[int]] = None) -> None:
    if ids is None:
        artists = lc.list_artists()
        _begin_app(stats, len(artists))
    else:
        artists = (lc.get_artist(arr_id) for arr_id in ids)
        _begin_app(stats, len(ids))
    for a_payload in artists:
        _sync_one_artist(db, lc, a_payload, stats, throttle=True)
        db.flush()
        _tick(stats)


def _sync_one_artist(
    db: Session, lc: LidarrClient, a_payload: dict[str, Any], stats: SyncStats, *, throttle: bool,
) -> Optional[Artist]:
    """One Lidarr artist with its albums and tracks (the scheduled pass and the webhook share it).
    Returns None when the artist is left alone (an id conflict)."""
    lidarr_artist_id = a_payload.get("id")
    if lidarr_artist_id is None:
        return _upsert_artist(db, a_payload, stats, throttle=throttle)

    track_files = lc.list_track_files(lidarr_artist_id)
    files_by_id = {f["id"]: f for f in track_files}
    # The paths Lidarr reports are how a scan row that owns those files is found (spec v2 3.1).
    artist = _upsert_artist(
        db, a_payload, stats, throttle=throttle,
        paths=[f["path"] for f in track_files if f.get("path")],
    )
    if artist is None:
        return None
    # The artist's library (its reported files and folder) is the default for its albums and tracks.
    from app.services import library_scope

    library = library_scope.record_library(
        db, "lidarr", [*[f["path"] for f in track_files if f.get("path")],
                       a_payload.get("path"), a_payload.get("rootFolderPath")])
    for alb_payload in lc.list_albums(lidarr_artist_id):
        lidarr_album_id = alb_payload.get("id")
        tracks = lc.list_tracks(lidarr_album_id) if lidarr_album_id is not None else []
        album_paths = [files_by_id[t["trackFileId"]]["path"] for t in tracks
                       if t.get("trackFileId") in files_by_id and files_by_id[t["trackFileId"]].get("path")]
        album = _upsert_album(db, artist, alb_payload, stats, throttle=throttle, paths=album_paths, library=library)
        if album is None or lidarr_album_id is None:
            continue
        # The album's library is its own files' (else the artist's). A track whose file is in another library
        # is not attached to this album, and no row is made for it here (the scan files it under its library).
        album_library = library_scope.record_library(db, "lidarr", album_paths) or library
        for trk_payload in tracks:
            file_path = (files_by_id.get(trk_payload.get("trackFileId")) or {}).get("path") if trk_payload.get("hasFile") else None
            track_library = library_scope.record_library(db, "lidarr", [file_path]) if file_path else None
            if track_library is not None and album_library is not None and track_library != album_library:
                _music_conflict(
                    stats, "track", trk_payload,
                    f"its file {file_path!r} is in {library_scope.library_names(db, {track_library})}, not in the "
                    f"library of its album {alb_payload.get('title')!r} "
                    f"({library_scope.library_names(db, {album_library})}); the track is left alone",
                    paths=[file_path])
                continue
            _upsert_track(db, album, trk_payload, files_by_id, stats, library=album_library)
    return artist


def _music_conflict(stats: SyncStats, what: str, payload: dict, why: str, kind: Optional[str] = None,
                    paths: Optional[list] = None) -> None:
    name = payload.get("artistName") or payload.get("title")
    stats.note_conflict(f"Lidarr {what} {payload.get('id')} ({name!r}): {why}", kind,
                        app="lidarr", item=what, arr_id=payload.get("id"), name=name,
                        paths=_reported_paths(payload, paths), why=why)


def _decide_music(db: Session, stats: SyncStats, payload: dict, what: str, rows: list, id_fields: list,
                  fold_fn, rank_fn, model, paths: Optional[list] = None):
    """Shared tail of the three Lidarr matchers: refuse when two rows (or a row and the record) carry
    different values of one id, adopt one, or fold certain duplicates inside a savepoint.
    `id_fields` is [(field name, the record's value)]. Returns (row, refused)."""
    for field_name, mine in id_fields:
        values = {getattr(r, field_name) for r in rows if getattr(r, field_name) is not None}
        if mine is not None:
            values.add(mine)
        if len(values) > 1:
            _music_conflict(stats, what, payload, f"candidates disagree on {field_name}", paths=paths)
            return None, True
    if len(rows) == 1:
        return rows[0], False
    rows.sort(key=lambda r: rank_fn(db, r))
    survivor = rows[0]
    sid = survivor.id
    from app.services.fold import AlbumFoldBlocked, CrossLibraryFold

    album_fold_blocked = 0
    tracks_changed = False
    try:
        with db.begin_nested():
            for loser in rows[1:]:
                result = fold_fn(db, survivor, loser)
                album_fold_blocked += result.get("album_fold_blocked", 0)
                tracks_changed |= result["tracks_changed"]
    except AlbumFoldBlocked as exc:
        exc.journal(db)
        stats.album_fold_blocked += 1
        return None, True
    except CrossLibraryFold:
        _music_conflict(stats, what, payload, "candidates hold files in different libraries", paths=paths)
        return None, True
    except Exception:
        log.exception("could not fold duplicate %ss for lidarr %s", what, payload.get("id"))
        stats.fold_failed += 1
        return None, True
    stats.folded += len(rows) - 1
    stats.album_fold_blocked += album_fold_blocked
    if tracks_changed and stats.progress is not None:
        stats.progress.tracks_folded = True
    return db.get(model, sid), False


def _match_artist(db: Session, payload: dict[str, Any], stats: SyncStats,
                  lidarr_id, mbid, name: str, paths: list[str], scope=None):
    from app.services import fold, library_scope, movie_versions, path_key

    found: dict = {}

    def add(a) -> None:
        if a is not None:
            found.setdefault(a.id, a)

    library, unresolved = scope if scope is not None else library_scope.resolve_record_library(
        db, "lidarr", [*paths, payload.get("path"), payload.get("rootFolderPath")])
    if unresolved:  # several music libraries and none identifiable: deferred, nothing matched (see _match_movie)
        _music_conflict(stats, "artist", payload, unresolved, kind="deferred",
                        paths=[*paths, payload.get("path"), payload.get("rootFolderPath")])
        return None, True

    # An artist whose files already sit in two libraries is never used (library_scope): it is reported, once per
    # record, and the record meets only rows of its own library. The Lidarr id is unique, so a row that holds it
    # and is not this library's alone cannot be adopted nor left beside a new row: the record is refused.
    noted: set = set()

    def usable(a) -> bool:
        if a is None or library is None:
            return a is not None
        libs = library_scope.artist_libs(db, a.id)
        if library_scope.spans(libs) and a.id not in noted:
            noted.add(a.id)
            _music_conflict(stats, "artist", payload, library_scope.shared_why(db, "artist", a.id, a.name, libs))
        return not library_scope.spans(libs)

    if lidarr_id is not None:
        holder = db.scalar(select(Artist).where(Artist.lidarr_id == lidarr_id))
        if holder is not None:
            if not usable(holder) or not library_scope.only_in(library_scope.artist_libs(db, holder.id), library):
                if holder.id not in noted:
                    _music_conflict(stats, "artist", payload, "the Lidarr id is held by a row whose files are in another library")
                return None, True
            add(holder)
    for owner in path_key.owner_rows(db, MediaKind.track, paths):
        if not library_scope.owner_in_library(owner, library):
            continue
        t = db.get(Track, owner.ref_id)
        alb = db.get(Album, t.album_id) if t is not None else None
        owner_artist = db.get(Artist, alb.artist_id) if alb is not None else None
        if usable(owner_artist):
            add(owner_artist)
    if mbid:
        a = db.scalar(select(Artist).where(Artist.mbid == mbid))
        if a is not None and (a.id in found or (usable(a) and library_scope.only_in(library_scope.artist_libs(db, a.id), library))):
            add(a)
    rows = list(found.values())
    if not rows:
        norm = movie_versions._normalize_title(name)
        hits = [a for a in db.scalars(select(Artist).where(Artist.lidarr_id.is_(None))).all()
                if movie_versions._normalize_title(a.name or "") == norm
                and not (mbid and a.mbid and a.mbid != mbid)
                and usable(a)
                and library_scope.only_in(library_scope.artist_libs(db, a.id), library)]
        if len(hits) == 1:
            stats.matched_by_name += 1
            return hits[0], False
        if len(hits) > 1:
            stats.ambiguous += 1
        return None, False
    return _decide_music(db, stats, payload, "artist", rows,
                         [("lidarr_id", lidarr_id), ("mbid", mbid)],
                         fold.fold_artist, fold.artist_rank, Artist, paths=paths)


def _alias_target_usable(db: Session, stats: SyncStats, payload: dict, target: Artist, library,
                         paths: Optional[list] = None) -> bool:
    """Whether a merge alias's target may stand for this Lidarr record. With no known library (one library of the
    kind, or none) the install is the scope and the alias works as before. Otherwise the target must have no file
    outside the record's library; one that has files in another library, or in two, is refused and reported."""
    from app.services import library_scope

    if library is None:
        return True
    libs = library_scope.artist_libs(db, target.id)
    if library_scope.only_in(libs, library):
        return True
    _music_conflict(
        stats, "artist", payload,
        f"its merge alias points at artist {target.name!r} ({target.id}), whose files are in "
        f"{library_scope.library_names(db, libs)}, not in this record's library "
        f"{library_scope.library_names(db, {library})}; the alias is not used, a row of this library is "
        f"matched or made instead", kind="alias", paths=paths)
    return False


def _upsert_artist(
    db: Session, payload: dict[str, Any], stats: SyncStats, *, throttle: bool = False,
    paths: Optional[list[str]] = None,
) -> Optional[Artist]:
    """Layer one Lidarr artist's details onto a row. Never touches `media_files`.
    Returns None when the record is left alone (an id conflict)."""
    lidarr_id = payload.get("id")
    mbid = _nullify_sentinel(payload.get("foreignArtistId"))
    name = payload.get("artistName") or "Unknown Artist"

    # The record's library comes first, before any alias: an unresolved record in an install with several music
    # libraries is deferred whether or not an alias exists (library_scope.resolve_record_library).
    from app.services import library_scope

    scope = library_scope.resolve_record_library(
        db, "lidarr", [*(paths or []), payload.get("path"), payload.get("rootFolderPath")])
    if scope[1]:
        _music_conflict(stats, "artist", payload, scope[1], kind="deferred",
                        paths=[*(paths or []), payload.get("path"), payload.get("rootFolderPath")])
        return None

    # Route the incoming artist through any saved merge alias. A merged-away source (a collaboration credit an
    # admin folded into the main artist) resolves to its target instead of being recreated on the next sync. The
    # target counts only when it is in the record's library (or has no file): an alias into another library, or
    # into an artist spanning two, is refused and reported, and the record is matched or made in its own library
    # as if no alias existed. When the alias is used, the sync's fields go onto the target row, which keeps its
    # own mbid / name.
    _res_name, _res_mbid, target = resolve_artist(db, name=name, mbid=mbid)
    alias_name = None
    if target is not None:
        if _alias_target_usable(db, stats, payload, target, scope[0], paths=paths):
            artist = target
            stats.artists_upserted += 1
            stats.pending_artists.append(artist.id)
            return artist
        # Refused: the record's own row of this library is made, matched and named after the alias TARGET, the
        # same as the folder scan names it (scan_library._import_one_track), so a later scan of the library finds
        # this row instead of making a second one.
        alias_name = target.name

    artist, refused = _match_artist(db, payload, stats, lidarr_id, mbid, alias_name or name, paths or [], scope=scope)
    if refused:
        return None
    if artist is None:
        artist = Artist()
        db.add(artist)

    # Never overwrite a different id and never null one the row has.
    if lidarr_id is not None:
        artist.lidarr_id = lidarr_id
    if mbid and artist.mbid is None and _id_free(db, Artist, "mbid", mbid, artist):
        artist.mbid = mbid
    locked = metadata_locks.locked_fields(db, "artist", artist.id)
    if "name" not in locked:
        artist.name = alias_name or payload.get("artistName") or artist.name or "Unknown Artist"
    if "overview" not in locked:
        artist.overview = payload.get("overview")
    artist.genres = _genres(payload)

    db.flush()
    stats.artists_upserted += 1
    stats.pending_artists.append(artist.id)

    images = payload.get("images") or []
    thumb = download_art_on_sync(
        db,
        entity_kind=ENTITY_ARTIST, entity_id=artist.id, role=ROLE_THUMB,
        images=images, cover_type="poster", source_kind="lidarr",
        arr_base_url=arr_settings.url("lidarr"),
    )
    if thumb is None:
        thumb = download_art_on_sync(
            db,
            entity_kind=ENTITY_ARTIST, entity_id=artist.id, role=ROLE_THUMB,
            images=images, cover_type="banner", source_kind="lidarr",
            arr_base_url=arr_settings.url("lidarr"), arr_api_key=arr_settings.api_key("lidarr"),
        )
    _throttle_after(thumb, throttle=throttle)
    return artist


def _match_album(db: Session, artist: Artist, payload: dict[str, Any], stats: SyncStats, mbid, paths: list[str],
                 library=None):
    from app.services import fold, library_scope, movie_versions, path_key

    found: dict = {}

    def add(a) -> None:
        if a is not None:
            found.setdefault(a.id, a)

    # The album's own files say its library; with none reported, the artist's (passed in by the caller).
    library = library_scope.record_library(db, "lidarr", paths) or library

    # An album whose files already sit in two libraries is never used (library_scope); it is reported once.
    noted: set = set()

    def usable(a) -> bool:
        if a is None or library is None:
            return a is not None
        libs = library_scope.album_libs(db, a.id)
        if library_scope.spans(libs) and a.id not in noted:
            noted.add(a.id)
            _music_conflict(stats, "album", payload, library_scope.shared_why(db, "album", a.id, a.title, libs),
                            paths=[ntpath.dirname(p) for p in paths if p])
        return not library_scope.spans(libs)

    for owner in path_key.owner_rows(db, MediaKind.track, paths):
        if not library_scope.owner_in_library(owner, library):
            continue
        t = db.get(Track, owner.ref_id)
        owner_album = db.get(Album, t.album_id) if t is not None else None
        if usable(owner_album):
            add(owner_album)
    if mbid:
        a = db.scalar(select(Album).where(Album.mbid == mbid))
        if a is not None and (a.id in found or (usable(a) and library_scope.only_in(library_scope.album_libs(db, a.id), library))):
            add(a)
    if found:
        return _decide_music(db, stats, payload, "album", list(found.values()), [("mbid", mbid)],
                             fold.fold_album, fold.album_rank, Album, paths=paths)
    title = payload.get("title") or ""
    if not title:
        return None, False
    norm = movie_versions._normalize_title(title)
    hits = [a for a in db.scalars(select(Album).where(Album.artist_id == artist.id))
            if movie_versions._normalize_title(a.title or "") == norm and not (mbid and a.mbid and a.mbid != mbid)
            and usable(a)
            and library_scope.only_in(library_scope.album_libs(db, a.id), library)]
    if len(hits) > 1:
        stats.ambiguous += 1
        return None, True
    return (hits[0] if hits else None), False


def _album_parent(db: Session, artist: Artist, album: Optional[Album], payload: dict, stats: SyncStats,
                  paths: list[str], library) -> Artist:
    """The artist row an album of this Lidarr artist is filed under. Albums and tracks stay with a row of their own
    library: a Lidarr artist can report files in two music libraries, and its one row (chosen from every path) is
    in only one of them. An album that is already filed (with files in the other library) stays under its artist
    and the artist is not moved onto it; a new album of the other library goes to a row of that library (found by
    name, else made). Both are reported. With one music library nothing changes."""
    from app.services import library_scope

    if album is not None and album.artist_id == artist.id:
        return artist
    album_library = library_scope.record_library(db, "lidarr", paths) or library
    # The Lidarr artist's row stands in `library` (chosen from every reported path) even before it owns a file.
    libs = set(library_scope.artist_libs(db, artist.id))
    if library is not None:
        libs.add(library)
    if album is not None:
        libs |= library_scope.album_libs(db, album.id)
    if album_library is not None:
        libs.add(album_library)
    if not library_scope.spans(libs):
        return artist
    title = payload.get("title") or "Untitled"
    if album is not None:
        parent = db.get(Artist, album.artist_id) or artist
        _music_conflict(
            stats, "album", payload,
            f"album {title!r} ({album.id}) has files in {library_scope.library_names(db, library_scope.album_libs(db, album.id))} "
            f"and stays under its artist {parent.name!r} ({parent.id}); the Lidarr artist's row ({artist.id}) has files in "
            f"{library_scope.library_names(db, library_scope.artist_libs(db, artist.id))}",
            paths=[ntpath.dirname(p) for p in paths if p])
        return parent
    local = _library_local_artist(db, artist, album_library)
    _music_conflict(
        stats, "album", payload,
        f"album {title!r} is in {library_scope.library_names(db, {album_library})}, but the artist's row ({artist.id}) has files in "
        f"{library_scope.library_names(db, library_scope.artist_libs(db, artist.id))}; the album is filed under the artist row "
        f"{local.id} of {library_scope.library_names(db, {album_library})}",
        paths=[ntpath.dirname(p) for p in paths if p])
    return local


def _library_local_artist(db: Session, artist: Artist, library) -> Artist:
    """A row of `library` carrying the artist's name: an existing one with no Lidarr id and no file in another
    library (one with files in `library` first), else a new one. It has no Lidarr or MusicBrainz id: the Lidarr
    artist's own row keeps them."""
    from app.services import library_scope

    name = artist.name or "Unknown Artist"
    rows = [a for a in db.scalars(select(Artist).where(
        func.lower(Artist.name) == name.lower(), Artist.id != artist.id, Artist.lidarr_id.is_(None))).all()
        if library_scope.only_in(library_scope.artist_libs(db, a.id), library)]
    rows.sort(key=lambda a: library not in library_scope.artist_libs(db, a.id))
    if rows:
        return rows[0]
    local = Artist(name=name)
    db.add(local)
    db.flush()
    return local


def _upsert_album(
    db: Session, artist: Artist, payload: dict[str, Any], stats: SyncStats,
    *, throttle: bool = False, paths: Optional[list[str]] = None, library=None,
) -> Optional[Album]:
    mbid = _nullify_sentinel(payload.get("foreignAlbumId"))
    album, refused = _match_album(db, artist, payload, stats, mbid, paths or [], library)
    if refused:
        return None
    parent = _album_parent(db, artist, album, payload, stats, paths or [], library)
    if album is None and parent is not artist:
        # A row of the other library took the album before: find it again there, not by the Lidarr artist.
        album, refused = _match_album(db, parent, payload, stats, mbid, paths or [], library)
        if refused:
            return None
    if album is None:
        album = Album(artist_id=parent.id, title=payload.get("title") or "Untitled")
        db.add(album)

    album.artist_id = parent.id
    if mbid and album.mbid is None and _id_free(db, Album, "mbid", mbid, album):
        album.mbid = mbid
    locked = metadata_locks.locked_fields(db, "album", album.id)
    if "title" not in locked:
        album.title = payload.get("title") or album.title or "Untitled"
    release = payload.get("releaseDate")
    if release and "release_date" not in locked:
        try:
            album.release_date = _parse_iso(release).date() if "T" in release else _parse_iso(release + "T00:00:00Z").date()
        except ValueError:
            pass
    if "genres" not in locked:
        album.genres = _genres(payload)

    # Copy Lidarr-supplied metadata fields the metadata-enrichment runner
    # may also touch on its MB pass. Doing it here means the row carries
    # something useful even before the deferred enrichment fires (and on
    # rows where MB returns no release-group).
    album_type = payload.get("albumType")
    if isinstance(album_type, str) and album_type.strip():
        album.album_type = album_type.strip()
    secondaries = payload.get("secondaryTypes") or []
    if isinstance(secondaries, list):
        album.secondary_types = [s for s in secondaries if isinstance(s, str)]
    disambiguation = payload.get("disambiguation")
    if isinstance(disambiguation, str):
        album.disambiguation = disambiguation or None
    label_value = payload.get("label")
    if isinstance(label_value, list) and label_value:
        first = label_value[0]
        if isinstance(first, str) and first.strip():
            album.label = first.strip()[:256]
    elif isinstance(label_value, str) and label_value.strip():
        album.label = label_value.strip()[:256]

    db.flush()
    stats.albums_upserted += 1
    stats.pending_albums.append(album.id)

    album_images = payload.get("images") or []
    cover = download_art_on_sync(
        db,
        entity_kind=ENTITY_ALBUM, entity_id=album.id, role=ROLE_COVER,
        images=album_images, cover_type="cover", source_kind="lidarr",
        arr_base_url=arr_settings.url("lidarr"),
    )
    if cover is None:
        cover = download_art_on_sync(
            db,
            entity_kind=ENTITY_ALBUM, entity_id=album.id, role=ROLE_COVER,
            images=album_images, cover_type="poster", source_kind="lidarr",
            arr_base_url=arr_settings.url("lidarr"), arr_api_key=arr_settings.api_key("lidarr"),
        )
    _throttle_after(cover, throttle=throttle)
    return album


def _upsert_track(
    db: Session,
    album: Album,
    payload: dict[str, Any],
    files_by_id: dict[int, dict[str, Any]],
    stats: SyncStats,
    library=None,
) -> Optional[Track]:
    """Layer one Lidarr track's details onto a row. Never touches `media_files`.
    Returns None when the record is left alone (an id conflict).

    Identity comes from the MBID and from the file at the reported path (same library only). The album's
    disc and track number is the weakest signal: it names the row only when nothing stronger does, and it is
    never used to join two tracks that each own a file. A track that owns a file keeps the numbering the disk
    gave it, and no track is moved onto a slot another track holds (`uq_tracks_album_disc_track`)."""
    from app.services import fold, library_scope, path_key

    mbid = _nullify_sentinel(payload.get("foreignTrackId"))
    # Lidarr returns trackNumber as a string (e.g. "1", "A1" for vinyl sides).
    # mediumNumber comes back as int but we coerce defensively.
    track_number = _safe_int(payload.get("trackNumber"))
    disc_number = _safe_int(payload.get("mediumNumber")) or 1

    file_id = payload.get("trackFileId") or 0
    file_path = None
    if payload.get("hasFile") and file_id and file_id in files_by_id:
        file_path = files_by_id[file_id].get("path")
    library = library_scope.record_library(db, "lidarr", [file_path]) or library

    # Collect every candidate (spec v2 3.1): the MBID row and the row that owns the file at the reported
    # path first; the row at this album's disc and track number only when neither found anything.
    found: dict = {}

    def add(t) -> None:
        if t is not None:
            found.setdefault(t.id, t)

    if mbid:
        t = db.scalar(select(Track).where(Track.mbid == mbid))
        if t is not None and library_scope.present_in(library_scope.track_libs(db, t.id), library):
            add(t)
    if file_path:
        for owner in path_key.owner_rows(db, MediaKind.track, [file_path]):
            if library_scope.owner_in_library(owner, library):
                add(db.get(Track, owner.ref_id))
    if not found and track_number is not None:
        slot = db.scalar(select(Track).where(
            Track.album_id == album.id, Track.disc_number == disc_number, Track.track_number == track_number))
        if slot is not None and library_scope.present_in(library_scope.track_libs(db, slot.id), library):
            add(slot)
    rows = list(found.values())
    track = None
    if rows:
        track, refused = _decide_music(db, stats, payload, "track", rows, [("mbid", mbid)],
                                       fold.fold_track, fold.track_rank, Track, paths=[file_path])
        if refused:
            return None
    created = track is None
    if created:
        # A slot another row holds (it was set aside above for its library) must not be taken a second time:
        # a track with no number never collides.
        slot_held = track_number is not None and db.scalar(select(Track.id).where(
            Track.album_id == album.id, Track.disc_number == disc_number,
            Track.track_number == track_number).limit(1)) is not None
        track = Track(
            album_id=album.id,
            title=payload.get("title") or "Untitled",
            track_number=None if slot_held else track_number,
            disc_number=disc_number,
        )
        db.add(track)

    if mbid and track.mbid is None and _id_free(db, Track, "mbid", mbid, track):
        track.mbid = mbid
    locked = metadata_locks.locked_fields(db, "track", track.id)
    if "title" not in locked:
        track.title = payload.get("title") or track.title or "Untitled"
    if not created and not _owns_file(db, track.id):
        # A file-less row takes Lidarr's numbering unless another track on its album already holds that slot.
        taken = track_number is not None and db.scalar(select(Track.id).where(
            Track.album_id == track.album_id, Track.disc_number == disc_number,
            Track.track_number == track_number, Track.id != track.id).limit(1)) is not None
        if not taken:
            if "track_number" not in locked:
                track.track_number = track_number
            if "disc_number" not in locked:
                track.disc_number = disc_number
    track.duration_sec = _ms_to_seconds(payload.get("duration"))

    db.flush()
    stats.tracks_upserted += 1

    # Details only: the folder scan owns the files (spec section 3). A path on a drive letter this
    # process cannot open, that no scanned file owns, hints at a missing path mapping.
    if file_path:
        drive = drive_of(file_path)
        if drive and not _drive_visible(drive) and not path_key.owner_rows(db, MediaKind.track, [file_path]):
            stats.missing_drives[drive] = stats.missing_drives.get(drive, 0) + 1

    return track


# ---------------------------------------------------------------------------
# Media file helpers
# ---------------------------------------------------------------------------
def _upsert_media_file(
    db: Session,
    *,
    kind: MediaKind,
    ref_id,
    path: str,
    arr_file: dict[str, Any],
    stats: SyncStats,
    app: Optional[str] = None,
) -> Optional[MediaFile]:
    # Rewrite any user-session-only drive letters (e.g. `N:\\`) to the UNC
    # path before the UNIQUE lookup. Keeps stored paths canonical and makes
    # every downstream read (ffprobe, os.path.exists, HLS) resolve under
    # whatever account the service is running as.
    path = translate_path(path, db) or path
    # The path comes from a remote service. Hold it to the library folders
    # before anything stats, probes or stores it, so a hostile or mistaken
    # *arr cannot get an outside file parsed or marked ready.
    if not media_paths.is_contained(db, path):
        stats.files_refused += 1
        log.warning(
            "refused *arr path outside the library folders (kind=%s ref_id=%s): %s",
            kind.value, ref_id, path,
        )
        return None
    existing = db.scalar(select(MediaFile).where(MediaFile.path == path))
    is_new = existing is None
    if is_new:
        mf = MediaFile(kind=kind, ref_id=ref_id, path=path)
        db.add(mf)
    else:
        mf = existing
        mf.kind = kind
        mf.ref_id = ref_id

    # Stamp the library this *arr root folder maps to (per-library *arr mapping,
    # defaulting to the first library of the app's kind).
    if app is not None:
        lib_id = arr_library_map.library_for(db, app, path)
        if lib_id is not None:
            mf.library_id = lib_id

    mf.size_bytes = arr_file.get("size") or mf.size_bytes

    # Seed codec info from the *arr payload; ffprobe will overwrite with the truth.
    media_info = arr_file.get("mediaInfo") or {}
    if media_info:
        mf.video_codec = media_info.get("videoCodec") or mf.video_codec
        mf.audio_codec = media_info.get("audioCodec") or mf.audio_codec
        mf.audio_channels = _first_int(media_info.get("audioChannels")) or mf.audio_channels
        mf.width = media_info.get("width") or mf.width
        mf.height = media_info.get("height") or mf.height
        mf.duration_sec = _ms_to_seconds(media_info.get("runTime")) or mf.duration_sec

    if not mf.container:
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        mf.container = ext or None

    db.flush()
    if is_new:
        history_keys.relink_history(db, mf)
    stats.files_upserted += 1

    # Probe when we haven't yet, or when the file isn't in 'ready' state.
    if mf.scan_state != ScanState.ready or mf.probed_at is None:
        _probe_and_update(db, mf, stats)
    if mf.scan_state == ScanState.ready:
        stats.files_ready += 1

    # Drop stale siblings. Sonarr/Radarr/Lidarr each hold exactly one current
    # file per item, so any other MediaFile with the same (kind, ref_id) at a
    # different path is a leftover from a prior rename or re-import. Keeping
    # it around surfaces a stale 'missing' (or worse, 'ready' but dead) row on
    # the detail page alongside the real file. FK cascades from
    # watch_progress and watch_history handle the user-facing side cleanly.
    pruned = db.execute(
        delete(MediaFile).where(
            MediaFile.kind == kind,
            MediaFile.ref_id == ref_id,
            MediaFile.path != path,
        )
    ).rowcount or 0
    if pruned:
        stats.files_pruned += pruned
        log.info(
            "pruned %d stale media_file rows for kind=%s ref_id=%s",
            pruned, kind.value, ref_id,
        )
    return mf


def _probe_and_update(db: Session, mf: MediaFile, stats: SyncStats) -> None:
    result = ffprobe.probe(mf.path)
    if result is None:
        if not os.path.exists(mf.path):
            mf.scan_state = ScanState.missing
            if mf.missing_since is None:
                mf.missing_since = datetime.now(timezone.utc)
            stats.files_missing += 1
            drive = drive_of(mf.path)
            # Only a drive letter this process cannot open counts: a file missing
            # from a drive that is here is just missing.
            if drive and not _drive_visible(drive):
                stats.missing_drives[drive] = stats.missing_drives.get(drive, 0) + 1
        else:
            mf.scan_state = ScanState.error
            stats.errors += 1
        return

    mf.container = result.container or mf.container
    mf.size_bytes = result.size_bytes or mf.size_bytes
    mf.duration_sec = result.duration_sec or mf.duration_sec
    mf.bitrate_kbps = result.bitrate_kbps or mf.bitrate_kbps
    mf.video_codec = result.video_codec or mf.video_codec
    mf.audio_codec = result.audio_codec or mf.audio_codec
    mf.audio_channels = result.audio_channels or mf.audio_channels
    mf.width = result.width or mf.width
    mf.height = result.height or mf.height
    mf.probed_at = datetime.now(timezone.utc)
    mf.scan_state = ScanState.ready
    mf.missing_since = None
    stats.files_probed += 1


def _mark_missing_for_ref(
    db: Session, kind: MediaKind, ref_id, stats: SyncStats,
) -> None:
    """If *arr says no file for this record, mark any existing media_file missing."""
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(MediaFile).where(MediaFile.kind == kind, MediaFile.ref_id == ref_id)
    ).all()
    for mf in rows:
        if mf.scan_state != ScanState.missing:
            mf.scan_state = ScanState.missing
            if mf.missing_since is None:
                mf.missing_since = now
            stats.files_missing += 1


# ---------------------------------------------------------------------------
# Single-record webhook refreshers
# ---------------------------------------------------------------------------
def refresh_movie(db: Session, radarr_id: int, stats: Optional[SyncStats] = None) -> Optional[Movie]:
    """Pass `stats`, then call `schedule_pending_enrichment(stats)` after the commit."""
    if not arr_settings.configured("radarr"):
        return None
    with RadarrClient(*arr_settings.creds("radarr")) as rc:
        payload = rc.get_movie(radarr_id)
    stats = stats if stats is not None else SyncStats()
    movie = _upsert_movie(db, payload, stats)
    # Like refresh_artist: a webhook refresh logs its own summary, so a record left alone is listed here too.
    stats.log_summary()
    return movie


def refresh_series(db: Session, sonarr_id: int) -> Optional[Series]:
    if not arr_settings.configured("sonarr"):
        return None
    with SonarrClient(*arr_settings.creds("sonarr")) as sc:
        payload = sc.get_series(sonarr_id)
        stats = SyncStats()
        episodes = sc.list_episodes(sonarr_id)
        episode_files = sc.list_episode_files(sonarr_id)
        series = _upsert_series(
            db, payload, stats, paths=[f["path"] for f in episode_files if f.get("path")],
        )
        if series is None:
            stats.log_summary()
            return None
        files_by_id = {f["id"]: f for f in episode_files}
        for ep_payload in episodes:
            season_num = ep_payload.get("seasonNumber")
            if season_num is None:
                continue
            existing_season = db.scalar(
                select(Season).where(
                    Season.series_id == series.id,
                    Season.season_number == season_num,
                )
            )
            if existing_season is None:
                db.add(Season(series_id=series.id, season_number=season_num))
                db.flush()
            _upsert_episode(db, series, ep_payload, files_by_id, stats)
        _resolve_series_requests(db, payload, episodes, files_by_id)
    stats.log_summary()
    return series


def rescan_series(db: Session, sonarr_id: int) -> Optional[Series]:
    """Reconcile a series folder with Sonarr, then pull updated state.

    Intended for the case where the user dropped a file into the series
    folder outside Sonarr's import pipeline. Two-step flow, because one
    Sonarr command alone doesn't cover it:

        1. RescanSeries: refreshes Sonarr's EpisodeFile rows against disk.
           Flips hasFile=False on files that vanished, but does NOT import
           brand-new files.
        2. ManualImport: GET /api/v3/manualimport walks the series folder,
           parses filenames, and returns candidate (path, episodeIds, quality)
           tuples. We drop any candidate with a non-empty `rejections` list
           or without at least one parsed episode (Sonarr won't import those
           anyway), then POST ManualImport with importMode=Auto to let
           Sonarr slot the files under the right episodes.
        3. refresh_series: pulls the resulting state into F7FIVE0.

    DownloadedEpisodesScan is NOT used: Sonarr explicitly rejects any path
    that maps to an existing series folder, so it would no-op on the case
    this function exists to solve.

    The caller is responsible for committing. Raises ArrClientError on
    unrecoverable Sonarr failures; transient poll failures are swallowed
    so refresh_series still runs.
    """
    if not arr_settings.configured("sonarr"):
        return None

    with SonarrClient(*arr_settings.creds("sonarr")) as sc:
        # Step 1: reconcile known files against disk.
        rescan_envelope = sc.rescan_series(sonarr_id)
        _wait_for_sonarr_command(
            sc, rescan_envelope, label=f"rescan sonarr_id={sonarr_id}",
        )

        # Step 2: ask Sonarr to parse the folder and auto-import new files.
        try:
            series_payload = sc.get_series(sonarr_id)
        except ArrClientError:
            log.exception("sonarr get_series failed for sonarr_id=%s", sonarr_id)
            series_payload = {}
        series_path = series_payload.get("path")

        if series_path:
            try:
                candidates = sc.manual_import_candidates(
                    folder=series_path,
                    series_id=sonarr_id,
                    filter_existing_files=True,
                )
            except ArrClientError:
                log.exception(
                    "sonarr manualimport list failed for sonarr_id=%s path=%s",
                    sonarr_id, series_path,
                )
                candidates = []

            importable = [_manual_import_spec(c) for c in candidates if _is_importable(c)]
            skipped = len(candidates) - len(importable)
            log.info(
                "sonarr manualimport sonarr_id=%s path=%s candidates=%d importable=%d "
                "skipped=%d",
                sonarr_id, series_path, len(candidates), len(importable), skipped,
            )
            if importable:
                try:
                    mi_envelope = sc.manual_import_command(importable, import_mode="Auto")
                    _wait_for_sonarr_command(
                        sc, mi_envelope,
                        label=f"manualimport sonarr_id={sonarr_id}",
                        timeout_sec=_MANUAL_IMPORT_POLL_TIMEOUT_SEC,
                    )
                except ArrClientError:
                    log.exception(
                        "sonarr manualimport command failed for sonarr_id=%s", sonarr_id,
                    )
        else:
            log.warning(
                "sonarr sonarr_id=%s has no path; skipping manualimport step",
                sonarr_id,
            )

    return refresh_series(db, sonarr_id)


def _wait_for_sonarr_command(
    sc: "SonarrClient",
    envelope: Any,
    *,
    label: str,
    timeout_sec: float = _RESCAN_POLL_TIMEOUT_SEC,
) -> None:
    """Block until a Sonarr command reaches a terminal status. Transient
    poll errors are swallowed; timeout logs a warning but returns so the
    caller can proceed (refresh_series will still pick up whatever landed)."""
    command_id = envelope.get("id") if isinstance(envelope, dict) else None
    if command_id is None:
        return
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            state = sc.get_command(command_id)
        except ArrClientError:
            time.sleep(_RESCAN_POLL_INTERVAL_SEC)
            continue
        status = (state or {}).get("status", "").lower()
        if status in ("completed", "failed", "aborted"):
            log.info("sonarr %s command=%s status=%s", label, command_id, status)
            return
        time.sleep(_RESCAN_POLL_INTERVAL_SEC)
    log.warning(
        "sonarr %s command=%s did not finish within %ds; continuing anyway",
        label, command_id, int(timeout_sec),
    )


def _is_importable(candidate: dict[str, Any]) -> bool:
    """Sonarr returns every parsed file plus rejection metadata. We only
    auto-import entries that parsed cleanly AND mapped to at least one
    episode; anything else would need manual operator attention on the
    Sonarr side and we shouldn't silently guess on their behalf."""
    if candidate.get("rejections"):
        return False
    episodes = candidate.get("episodes") or []
    if not episodes:
        return False
    return bool(candidate.get("path"))


def _manual_import_spec(candidate: dict[str, Any]) -> dict[str, Any]:
    """Trim a manualimport candidate down to the fields the ManualImport
    command requires. Pulled straight from the GET response so we don't
    guess at quality/languages, since Sonarr already did the parse."""
    spec: dict[str, Any] = {
        "path": candidate["path"],
        "seriesId": (candidate.get("series") or {}).get("id"),
        "episodeIds": [e.get("id") for e in (candidate.get("episodes") or []) if e.get("id")],
        "quality": candidate.get("quality"),
        "languages": candidate.get("languages") or [],
    }
    if candidate.get("releaseGroup"):
        spec["releaseGroup"] = candidate["releaseGroup"]
    if candidate.get("indexerFlags") is not None:
        spec["indexerFlags"] = candidate["indexerFlags"]
    if candidate.get("episodeFileId"):
        spec["episodeFileId"] = candidate["episodeFileId"]
    return spec


def refresh_artist(db: Session, lidarr_id: int, stats: Optional[SyncStats] = None) -> Optional[Artist]:
    """Pass `stats`, then call `schedule_pending_enrichment(stats)` after the commit."""
    if not arr_settings.configured("lidarr"):
        return None
    with LidarrClient(*arr_settings.creds("lidarr")) as lc:
        payload = lc.get_artist(lidarr_id)
        stats = stats if stats is not None else SyncStats()
        artist = _sync_one_artist(db, lc, payload, stats, throttle=False)
    # The refresh logs its own summary, so a refused alias or a deferred record is listed one per line here too.
    stats.log_summary()
    return artist


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------
def _genres(payload: dict[str, Any]) -> list[str]:
    """Pull a clean list of genre strings off a Lidarr artist or album
    payload. Empty when source omits the field. Strips blanks so we
    don't surface '' in the UI."""
    raw = payload.get("genres") or []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for g in raw:
        if isinstance(g, str):
            s = g.strip()
            if s:
                out.append(s)
    return out


def _image_url(images: list[dict[str, Any]], cover_type: str) -> Optional[str]:
    for img in images:
        if img.get("coverType", "").lower() == cover_type.lower():
            remote = img.get("remoteUrl")
            if remote:
                return remote
            # Lidarr's "url" field is a local filesystem path when
            # remoteUrl is absent.  Only use it if it looks like a URL.
            local = img.get("url") or ""
            if local.startswith("http"):
                return local
            return None
    return None


def _throttle_after(
    result: Optional[ArtOverride], *, throttle: bool,
) -> None:
    """Sleep the configured inter-image delay after a successful download.

    Skips the sleep when nothing was fetched (None result) or when the
    caller flagged throttle=False (webhook-triggered single-entity sync,
    where one extra image doesn't merit pacing). Best-effort: a result
    representing an existing row that wasn't re-downloaded still sleeps,
    which is fine since the sleep is upper-bounded by the sync interval.
    """
    if not throttle or result is None:
        return
    if settings.art_download_delay_ms <= 0:
        return
    time.sleep(settings.art_download_delay_ms / 1000.0)


def _parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp. Accepts trailing Z."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def _ms_to_seconds(value) -> Optional[int]:
    """Lidarr durations are milliseconds; Sonarr runtime is sometimes a
    'HH:MM:SS' string. Best-effort convert to seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value > 10000:  # heuristically milliseconds
            return int(value / 1000)
        return int(value)
    if isinstance(value, str):
        parts = value.split(":")
        try:
            parts = [int(p) for p in parts]
        except ValueError:
            return None
        if len(parts) == 3:
            h, m, s = parts
            return h * 3600 + m * 60 + s
        if len(parts) == 2:
            m, s = parts
            return m * 60 + s
        if len(parts) == 1:
            return parts[0]
    return None


def _nullify_sentinel(value):
    """Treat *arr sentinel values (0 for ints, '' / '0' / '00000000-0000-0000-0000-000000000000'
    for strings) as missing metadata. Returning None lets many unmapped rows
    coexist under a UNIQUE constraint (Postgres allows multiple NULLs) and
    stops the 'fallback lookup by external id' from silently merging them."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value  # leave booleans alone
    if isinstance(value, (int, float)):
        return None if value == 0 else value
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if s == "0":
            return None
        if s.lower() == "00000000-0000-0000-0000-000000000000":
            return None
        return s
    return value


def _safe_int(value) -> Optional[int]:
    """Coerce a payload value to int. Strips leading non-digits (vinyl side
    prefixes like 'A1' → 1). Returns None if nothing numeric is present."""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        # Handle pure int strings first.
        try:
            return int(s)
        except ValueError:
            pass
        # Fall back to pulling the first run of digits (e.g. 'A1' → 1).
        digits = ""
        started = False
        for ch in s:
            if ch.isdigit():
                digits += ch
                started = True
            elif started:
                break
        try:
            return int(digits) if digits else None
        except ValueError:
            return None
    return None


def _first_int(value) -> Optional[int]:
    """audioChannels sometimes comes in as '5.1' or '2'. Take the leading int."""
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        digits = ""
        for ch in value:
            if ch.isdigit():
                digits += ch
            else:
                break
        try:
            return int(digits) if digits else None
        except ValueError:
            return None
    return None
