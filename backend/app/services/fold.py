"""What every fold keeps when two rows of one item become one (spec v2 section 4).

`fold_art`: per (entity kind, role) the art row with the higher provenance rank
wins, the survivor's on a tie. `fold_locked`: a field the admin locked on the
loser travels to the survivor with its lock. Neither deletes an image file: a
dropped art row only leaves the table; the journal records where its file is.
`journal` keeps the newest 500 fold records in `app_settings` for a person to
repair by hand.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models.art import ArtOverride
from app.models.metadata_lock import MetadataLock
from app.services import app_settings
from app.services.art import SYSTEM_USER_ID

log = logging.getLogger("f7five0.fold")

JOURNAL_KEY = "folder_base_fold_journal"
JOURNAL_CAP = 500

# Higher wins. An admin pick (set_by is a real user) is 5 whatever its kind.
ADMIN_RANK = 5
ART_FOLD_RANK: dict[str, int] = {
    "local": 4,                                           # a folder image the scan imported
    "tmdb": 3,
    "radarr": 2, "sonarr": 2, "lidarr": 2,
}
AUTO_RANK = 1                                             # artist_auto, frame, feed and any other automatic kind

# The fields a lock can name, per kind (the metadata editor's list; a test keeps the two equal).
LOCKABLE_FIELDS: dict[str, set[str]] = {
    "movie": {"title", "sort_title", "year", "overview", "genres", "tagline", "runtime_min"},
    "series": {"title", "sort_title", "overview", "first_aired"},
    "episode": {"title", "overview", "air_date"},
    "artist": {"name", "sort_name", "overview", "country", "formed_year", "disbanded_year"},
    "album": {"title", "sort_title", "release_date", "genres"},
    "track": {"title", "sort_title", "track_number", "disc_number", "credited_as"},
}


def art_rank(row: ArtOverride) -> int:
    if row.set_by != SYSTEM_USER_ID:
        return ADMIN_RANK
    return ART_FOLD_RANK.get(row.source_kind, AUTO_RANK)


def fold_art(db: Session, kind: str, survivor_id: uuid.UUID, loser_id: uuid.UUID) -> list[dict[str, Any]]:
    """Move the loser's art to the survivor by rank. Returns journal notes."""
    notes: list[dict[str, Any]] = []
    loser_rows = db.scalars(select(ArtOverride).where(
        ArtOverride.entity_kind == kind, ArtOverride.entity_id == loser_id)).all()
    for lr in loser_rows:
        sr = db.get(ArtOverride, (kind, survivor_id, lr.role))
        if sr is None:
            decision = "moved"
        elif art_rank(lr) > art_rank(sr):
            decision = "loser_wins"
        else:
            decision = "survivor_kept"
        notes.append({
            "role": lr.role, "decision": decision, "loser_path": lr.local_path,
            "loser_source": lr.source_kind, "loser_rank": art_rank(lr),
            "survivor_path": sr.local_path if sr is not None else None,
            "survivor_rank": art_rank(sr) if sr is not None else None,
        })
        if decision == "survivor_kept":
            db.execute(delete(ArtOverride).where(
                ArtOverride.entity_kind == kind, ArtOverride.entity_id == loser_id,
                ArtOverride.role == lr.role))
            continue
        if decision == "loser_wins":
            db.execute(delete(ArtOverride).where(
                ArtOverride.entity_kind == kind, ArtOverride.entity_id == survivor_id,
                ArtOverride.role == lr.role))
        db.execute(update(ArtOverride).where(
            ArtOverride.entity_kind == kind, ArtOverride.entity_id == loser_id,
            ArtOverride.role == lr.role).values(entity_id=survivor_id))
    db.flush()
    return notes


def fold_locked(db: Session, kind: str, survivor: Any, loser: Any) -> list[dict[str, Any]]:
    """A field locked on the loser and not on the survivor: copy the loser's
    value to the survivor and add the lock. Locked on both: the survivor's value
    stays and the loser's is only journaled. Deletes the loser's lock rows."""
    notes: list[dict[str, Any]] = []
    fields = LOCKABLE_FIELDS.get(kind, set())
    surv_locks = set(db.scalars(select(MetadataLock.field_name).where(
        MetadataLock.entity_kind == kind, MetadataLock.entity_id == survivor.id)).all())
    for lock in db.scalars(select(MetadataLock).where(
            MetadataLock.entity_kind == kind, MetadataLock.entity_id == loser.id)).all():
        name = lock.field_name
        value = getattr(loser, name, None) if name in fields else None
        if name in surv_locks:
            notes.append({"field": name, "decision": "both_locked_survivor_kept",
                          "loser_value": _jsonable(value)})
            continue
        if name in fields and hasattr(survivor, name):
            setattr(survivor, name, value)
        db.add(MetadataLock(id=uuid.uuid4(), entity_kind=kind, entity_id=survivor.id,
                            field_name=name, locked_at=lock.locked_at))
        notes.append({"field": name, "decision": "copied_with_lock", "value": _jsonable(value)})
    db.execute(delete(MetadataLock).where(
        MetadataLock.entity_kind == kind, MetadataLock.entity_id == loser.id))
    db.flush()
    return notes


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return str(v)


def journal(db: Session, kind: str, survivor_id, loser_id, **details: Any) -> None:
    cur = app_settings.get(db, JOURNAL_KEY) or {}
    entries = list(cur.get("entries") or [])
    entries.append({
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind, "survivor": str(survivor_id), "loser": str(loser_id), **details,
    })
    app_settings.put(db, JOURNAL_KEY, {"entries": entries[-JOURNAL_CAP:]})


# ---------------------------------------------------------------------------
# Series (spec v2 3.2): seasons, episodes, their files and history, art, locks, collections
# ---------------------------------------------------------------------------
def move_collection_items(db: Session, kind: str, survivor_id, loser_id) -> int:
    """Collection memberships of the loser move over, unless the survivor is already in that collection."""
    from app.models.collection import CollectionItem

    have = set(db.scalars(select(CollectionItem.collection_id).where(
        CollectionItem.entity_kind == kind, CollectionItem.entity_id == survivor_id)).all())
    if have:
        db.execute(delete(CollectionItem).where(
            CollectionItem.entity_kind == kind, CollectionItem.entity_id == loser_id,
            CollectionItem.collection_id.in_(have)))
    res = db.execute(update(CollectionItem).where(
        CollectionItem.entity_kind == kind, CollectionItem.entity_id == loser_id
    ).values(entity_id=survivor_id))
    return res.rowcount or 0


def series_rank(db: Session, s) -> tuple:
    """Survivor order (spec v2 3.2): a Sonarr id, more ready files, a TVDB/TMDB id, the oldest, the lowest id."""
    from app.models.media_file import MediaFile, MediaKind, ScanState
    from app.models.tv import Episode

    ready = db.scalar(select(func.count()).select_from(MediaFile).where(
        MediaFile.kind == MediaKind.episode, MediaFile.scan_state == ScanState.ready,
        MediaFile.ref_id.in_(select(Episode.id).where(Episode.series_id == s.id)))) or 0
    created = s.created_at.replace(tzinfo=None) if s.created_at else datetime.max
    return (s.sonarr_id is None, -ready, s.tvdb_id is None and s.tmdb_id is None, created, str(s.id))


def fold_series(db: Session, survivor, loser) -> dict[str, Any]:
    """Move everything of `loser` onto `survivor`, then delete the loser. Raises on any problem (the caller's
    savepoint puts both rows back). Episode collisions move the files and history, never delete a file row."""
    from app.models.media_file import MediaFile, MediaKind
    from app.models.playback import WatchHistory
    from app.models.tv import Episode, Season

    assert_same_library(db, "series", survivor, loser)
    # 1. External ids: free the loser's unique values first, then the survivor fills what it lacks.
    ids = {n: getattr(loser, n) for n in ("sonarr_id", "tvdb_id", "tmdb_id")}
    for n in ids:
        setattr(loser, n, None)
    db.flush()
    for n, v in ids.items():
        if v is not None and getattr(survivor, n) is None:
            setattr(survivor, n, v)
    if loser.overrides:
        survivor.overrides = {**dict(loser.overrides), **dict(survivor.overrides or {})}
    for n in ("overview", "first_aired", "poster_path", "backdrop_path"):
        if getattr(survivor, n) in (None, "") and getattr(loser, n) not in (None, ""):
            setattr(survivor, n, getattr(loser, n))
    db.flush()

    locks = fold_locked(db, "series", survivor, loser)
    art = fold_art(db, "series", survivor.id, loser.id)

    # 2. Seasons: a number both have folds the loser's season art in; the rest move.
    surv_seasons = {s.season_number: s for s in db.scalars(select(Season).where(Season.series_id == survivor.id)).all()}
    seasons_moved = seasons_merged = 0
    for ls in db.scalars(select(Season).where(Season.series_id == loser.id)).all():
        ss = surv_seasons.get(ls.season_number)
        if ss is None:
            ls.series_id = survivor.id
            surv_seasons[ls.season_number] = ls
            seasons_moved += 1
        else:
            art += fold_art(db, "season", ss.id, ls.id)
            if not ss.poster_path and ls.poster_path:
                ss.poster_path = ls.poster_path
            db.delete(ls)
            seasons_merged += 1
    db.flush()

    # 3. Episodes: a (season, episode) both have moves the loser episode's files and history onto the
    #    survivor's episode, then the loser episode is deleted by hand; the rest move.
    surv_eps = {(e.season_number, e.episode_number): e
                for e in db.scalars(select(Episode).where(Episode.series_id == survivor.id)).all()}
    moved_eps = merged_eps = files_moved = history_moved = 0
    moved_file_ids: list[str] = []
    for le in db.scalars(select(Episode).where(Episode.series_id == loser.id)).all():
        se = surv_eps.get((le.season_number, le.episode_number))
        if se is None:
            le.series_id = survivor.id
            surv_eps[(le.season_number, le.episode_number)] = le
            moved_eps += 1
            continue
        file_ids = [str(i) for i in db.scalars(select(MediaFile.id).where(
            MediaFile.kind == MediaKind.episode, MediaFile.ref_id == le.id)).all()]
        r1 = db.execute(update(MediaFile).where(
            MediaFile.kind == MediaKind.episode, MediaFile.ref_id == le.id).values(ref_id=se.id))
        r2 = db.execute(update(WatchHistory).where(
            WatchHistory.ref_kind == MediaKind.episode.value, WatchHistory.ref_id == le.id).values(ref_id=se.id))
        files_moved += r1.rowcount or 0
        history_moved += r2.rowcount or 0
        moved_file_ids += file_ids
        lv = le.tvdb_id
        le.tvdb_id = None
        db.flush()
        if lv is not None and se.tvdb_id is None:
            se.tvdb_id = lv
        for n in ("title", "overview", "air_date"):
            if getattr(se, n) in (None, "") and getattr(le, n) not in (None, ""):
                setattr(se, n, getattr(le, n))
        locks += fold_locked(db, "episode", se, le)
        db.execute(delete(Episode).where(Episode.id == le.id))
        merged_eps += 1
    db.flush()

    collections = move_collection_items(db, "series", survivor.id, loser.id)
    summary = {
        "seasons_moved": seasons_moved, "seasons_merged": seasons_merged,
        "episodes_moved": moved_eps, "episodes_merged": merged_eps,
        "files_moved": files_moved, "file_ids": moved_file_ids, "history_moved": history_moved,
        "collections_moved": collections,
    }
    journal(db, "series", survivor.id, loser.id, loser_title=loser.title,
            loser_ids={k: v for k, v in ids.items()}, locks=locks, art=art, **summary)
    # The loser's collections were loaded before the bulk updates: forget them so the delete cascades nothing moved.
    db.flush()
    db.expire_all()
    db.delete(db.get(type(loser), loser.id))
    db.flush()
    return summary


# ---------------------------------------------------------------------------
# Music (spec v2 3.2, 4.3): track, album and artist folds
# ---------------------------------------------------------------------------
class FoldError(Exception):
    """A fold that must not finish: the caller's savepoint puts both rows back."""


class AlbumFoldBlocked(FoldError):
    def __init__(self, survivor_id, loser_id, record_ids):
        super().__init__("a manual artist merge can still be undone")
        self.survivor_id, self.loser_id, self.record_ids = survivor_id, loser_id, record_ids

    def journal(self, db: Session) -> None:
        journal(db, "album_fold_blocked", self.survivor_id, self.loser_id,
                record_ids=[str(record_id) for record_id in self.record_ids])


class CrossLibraryFold(FoldError):
    """The rows hold files in more than one library; folding them would merge two libraries' entries."""

    def __init__(self, kind: str, libs):
        super().__init__(f"{kind} rows hold files in {len(libs)} libraries")
        self.kind, self.libs = kind, libs


def assert_same_library(db: Session, kind: str, *rows) -> None:
    """Raise `CrossLibraryFold` unless the files of all `rows` (kind: movie, series, artist, album, track)
    sit in at most one library. Runs before a fold changes anything, so the caller's savepoint has nothing to undo."""
    from app.services import library_scope

    libs: set = set()
    for row in rows:
        libs |= library_scope.LIBS_OF[kind](db, row.id)
    if len(libs) > 1:
        raise CrossLibraryFold(kind, libs)


def active_album_undos(db: Session):
    from app.models.music import ArtistMerge

    return db.execute(select(ArtistMerge.id, ArtistMerge.moved_album_ids)
                      .where(ArtistMerge.undone_at.is_(None)))


# Every foreign key whose target is one of the folded tables, and what handles it. A test walks Base.metadata and
# fails with the name of any key that is not listed here, so a new foreign key cannot be forgotten (spec v2 4.3).
FOLD_HANDLED_FKS: dict[str, set[str]] = {
    "tracks.id": {
        "track_audio_analysis.track_id",      # fold_track: one row kept, the other deleted, journaled
        "track_similarity.track_id",          # fold_track: repointed, self edges and duplicates deleted
        "track_similarity.similar_track_id",  # fold_track: same
        "track_plays.track_id",               # fold_track: repointed before the delete (SET NULL would lose plays)
    },
    "albums.id": {"tracks.album_id"},         # fold_album: tracks move or fold
    "artists.id": {
        "albums.artist_id",                   # fold_artist: albums move or fold
        "music_video_releases.artist_id",     # fold_artist: moved (a folder clash refuses the fold)
        "music_videos.artist_id",             # fold_artist: moved
        "artist_aliases.target_artist_id",    # fold_artist: repointed to the survivor
        "artist_merges.target_artist_id",     # fold_artist: repointed to the survivor
    },
    "series.id": {"seasons.series_id", "episodes.series_id"},   # fold_series
    "seasons.id": set(),
    "episodes.id": set(),
    "movies.id": set(),
}


def _fill_empty(survivor, loser, names) -> None:
    for n in names:
        if getattr(survivor, n, None) in (None, "", []) and getattr(loser, n, None) not in (None, "", []):
            setattr(survivor, n, getattr(loser, n))


def _free_ids(loser, names) -> dict[str, Any]:
    """Take the loser's unique ids off it (so the survivor may hold them), returning what they were."""
    ids = {n: getattr(loser, n) for n in names}
    for n in names:
        setattr(loser, n, None)
    return ids


def _fold_track_analysis(db: Session, sid, lid) -> dict[str, Any]:
    from app.models.audio_analysis import ANALYSIS_VERSION, TrackAudioAnalysis
    from app.models.media_file import MediaFile
    from app.services.audio_analysis import ready_track_media

    rows = {row.track_id: row for row in db.scalars(select(TrackAudioAnalysis).where(
        TrackAudioAnalysis.track_id.in_((sid, lid))))}
    if not rows:
        return {"kept_row_id": None, "reason": "no_rows", "invalidated": False}

    ready_ids = list(db.scalars(ready_track_media(sid).with_only_columns(MediaFile.id)))
    s_an, l_an = rows.get(sid), rows.get(lid)

    def valid_stamp(row):
        if (row is None or row.media_file_id not in ready_ids
                or row.analysis_version != ANALYSIS_VERSION or row.analyzed_at is None):
            return None
        stamp = row.analyzed_at
        return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)

    s_stamp, l_stamp = valid_stamp(s_an), valid_stamp(l_an)
    if s_an is None or l_an is None:
        kept, dropped, reason = (s_an or l_an), None, "only_row"
    elif l_stamp is not None and (s_stamp is None or l_stamp > s_stamp):
        kept, dropped = l_an, s_an
        reason = "newer_valid_row" if s_stamp is not None else "only_valid_row"
    else:
        kept, dropped = s_an, l_an
        if s_stamp is None:
            reason = "neither_valid_keep_survivor"
        elif l_stamp is None:
            reason = "only_valid_row"
        else:
            reason = "valid_tie_keep_survivor" if s_stamp == l_stamp else "newer_valid_row"

    if dropped is not None:
        db.delete(dropped)
        db.flush()  # Free the unique track_id before repointing the winning row.
    assert kept is not None
    invalidated = (s_stamp if kept is s_an else l_stamp) is None
    kept.track_id = sid
    if invalidated:
        kept.analyzed_at = None
        kept.media_file_id = ready_ids[0] if ready_ids else None
        kept.failure_count = 0   # a different file may now be the one analyzed
        kept.failed_at = None
    return {"kept_row_id": str(kept.id), "reason": reason, "invalidated": invalidated}


def fold_track(db: Session, survivor, loser) -> dict[str, Any]:
    from app.models.audio_analysis import TrackAudioAnalysis, TrackSimilarity
    from app.models.media_file import MediaFile, MediaKind
    from app.models.playback import PlaybackQueue, WatchHistory
    from app.models.track_play import TrackPlay
    from app.models.music import Track

    assert_same_library(db, "track", survivor, loser)
    sid, lid = survivor.id, loser.id
    ids = _free_ids(loser, ("mbid",))
    db.flush()
    for n, v in ids.items():
        if v is not None and getattr(survivor, n) is None:
            setattr(survivor, n, v)
    _fill_empty(survivor, loser, ("title", "sort_title", "track_number", "disc_number", "duration_sec", "credited_as"))
    if loser.overrides:
        survivor.overrides = {**dict(loser.overrides), **dict(survivor.overrides or {})}

    # 1. files and history (file ids never change), locks
    file_ids = [str(i) for i in db.scalars(select(MediaFile.id).where(
        MediaFile.kind == MediaKind.track, MediaFile.ref_id == lid)).all()]
    db.execute(update(MediaFile).where(MediaFile.kind == MediaKind.track, MediaFile.ref_id == lid).values(ref_id=sid))
    hist = db.execute(update(WatchHistory).where(
        WatchHistory.ref_kind == MediaKind.track.value, WatchHistory.ref_id == lid).values(ref_id=sid)).rowcount or 0
    locks = fold_locked(db, "track", survivor, loser)

    # 2. plays: repointed here, because the delete would set them to NULL and lose the user's counts
    plays = db.execute(update(TrackPlay).where(TrackPlay.track_id == lid).values(track_id=sid)).rowcount or 0

    # 3. Judge the analysis rows only after the files have their final owner.
    analysis = _fold_track_analysis(db, sid, lid)
    db.flush()

    # 4. similarity edges: repoint, but never a self edge and never a duplicate pair
    edges = db.scalars(select(TrackSimilarity).where(
        (TrackSimilarity.track_id == lid) | (TrackSimilarity.similar_track_id == lid))).all()
    pairs = {(e.track_id, e.similar_track_id) for e in db.scalars(select(TrackSimilarity).where(
        (TrackSimilarity.track_id == sid) | (TrackSimilarity.similar_track_id == sid))).all()}
    edges_moved = edges_dropped = 0
    for e in edges:
        a = sid if e.track_id == lid else e.track_id
        b = sid if e.similar_track_id == lid else e.similar_track_id
        if a == b or (a, b) in pairs:
            db.execute(delete(TrackSimilarity).where(TrackSimilarity.id == e.id))
            edges_dropped += 1
            continue
        e.track_id, e.similar_track_id = a, b
        pairs.add((a, b))
        edges_moved += 1
    db.flush()

    # 5. per-user queues that name the loser
    queues = 0
    for q in db.scalars(select(PlaybackQueue)).all():
        items = list(q.items or [])
        if any(isinstance(i, dict) and str(i.get("track_id")) == str(lid) for i in items):
            q.items = [({**i, "track_id": str(sid)} if isinstance(i, dict) and str(i.get("track_id")) == str(lid) else i)
                       for i in items]
            queues += 1
    db.flush()

    # 6. nothing may still name the loser
    left = {
        "track_plays": db.scalar(select(func.count()).select_from(TrackPlay).where(TrackPlay.track_id == lid)),
        "track_audio_analysis": db.scalar(select(func.count()).select_from(TrackAudioAnalysis).where(TrackAudioAnalysis.track_id == lid)),
        "track_similarity": db.scalar(select(func.count()).select_from(TrackSimilarity).where(
            (TrackSimilarity.track_id == lid) | (TrackSimilarity.similar_track_id == lid))),
        "media_files": db.scalar(select(func.count()).select_from(MediaFile).where(
            MediaFile.kind == MediaKind.track, MediaFile.ref_id == lid)),
    }
    if any(left.values()):
        raise FoldError("rows still name the track being folded: " + str({k: v for k, v in left.items() if v}))

    summary = {"files_moved": len(file_ids), "file_ids": file_ids, "history_moved": hist, "plays_moved": plays,
               "analysis": analysis, "edges_moved": edges_moved, "edges_dropped": edges_dropped,
               "queues_rewritten": queues, "tracks_changed": True}
    journal(db, "track", sid, lid, loser_title=loser.title, loser_ids=ids, locks=locks, **summary)
    db.flush()
    db.expire_all()
    db.execute(delete(Track).where(Track.id == lid))
    db.flush()
    return summary


def fold_album(db: Session, survivor, loser) -> dict[str, Any]:
    from app.models.music import Album, Track

    assert_same_library(db, "album", survivor, loser)
    album_ids = {str(survivor.id), str(loser.id)}
    record_ids = [record_id for record_id, moved in active_album_undos(db) if album_ids.intersection(moved)]
    if record_ids:
        raise AlbumFoldBlocked(survivor.id, loser.id, record_ids)

    ids = _free_ids(loser, ("mbid",))
    db.flush()
    for n, v in ids.items():
        if v is not None and getattr(survivor, n) is None:
            setattr(survivor, n, v)
    _fill_empty(survivor, loser, ("sort_title", "release_date", "cover_path", "credited_as", "album_type", "label",
                                  "disambiguation", "mb_rating", "genres", "secondary_types", "links"))
    if loser.overrides:
        survivor.overrides = {**dict(loser.overrides), **dict(survivor.overrides or {})}
    locks = fold_locked(db, "album", survivor, loser)
    art = fold_art(db, "album", survivor.id, loser.id)

    surv = {(t.disc_number, t.track_number): t for t in db.scalars(select(Track).where(Track.album_id == survivor.id)).all()
            if t.track_number is not None}
    moved = merged = 0

    for lt in db.scalars(select(Track).where(Track.album_id == loser.id)).all():
        key = (lt.disc_number, lt.track_number)
        st = surv.get(key) if lt.track_number is not None else None
        if st is None:
            lt.album_id = survivor.id
            if lt.track_number is not None:
                surv[key] = lt
            moved += 1
        else:
            fold_track(db, st, lt)
            merged += 1
    db.flush()
    collections = move_collection_items(db, "album", survivor.id, loser.id)
    summary = {"tracks_moved": moved, "tracks_merged": merged, "collections_moved": collections,
               "tracks_changed": bool(moved or merged)}
    journal(db, "album", survivor.id, loser.id, loser_title=loser.title, loser_ids=ids, locks=locks, art=art, **summary)
    db.flush()
    db.expire_all()
    db.execute(delete(Album).where(Album.id == loser.id))
    db.flush()
    return summary


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def fold_artist(db: Session, survivor, loser) -> dict[str, Any]:
    """Albums, tracks, music videos, alias and merge records of `loser` move onto `survivor`. The alias is
    saved only when the names differ (same-name duplicates need none)."""
    from app.models.music import Album, Artist, ArtistAlias, ArtistMerge, MusicVideo, MusicVideoRelease
    from app.services import artist_merge

    assert_same_library(db, "artist", survivor, loser)
    same_name = _norm(loser.name) == _norm(survivor.name)
    ids = _free_ids(loser, ("mbid", "lidarr_id"))
    db.flush()
    for n, v in ids.items():
        if v is not None and getattr(survivor, n) is None:
            setattr(survivor, n, v)
    _fill_empty(survivor, loser, ("sort_name", "overview", "image_path", "genres", "country", "artist_type",
                                  "formed_year", "disbanded_year", "links", "bio_text", "bio_source"))
    if loser.overrides:
        survivor.overrides = {**dict(loser.overrides), **dict(survivor.overrides or {})}
    locks = fold_locked(db, "artist", survivor, loser)
    art = fold_art(db, "artist", survivor.id, loser.id)

    # music video releases are unique per (artist, folder): a clash refuses the fold before anything is lost
    s_sub = set(db.scalars(select(MusicVideoRelease.source_subpath).where(MusicVideoRelease.artist_id == survivor.id)).all())
    releases = db.scalars(select(MusicVideoRelease).where(MusicVideoRelease.artist_id == loser.id)).all()
    clash = sorted(r.source_subpath for r in releases if r.source_subpath in s_sub)
    if clash:
        raise FoldError("both artists have a music video release in the folder " + ", ".join(repr(c) for c in clash))
    for r in releases:
        r.artist_id = survivor.id
    for v in db.scalars(select(MusicVideo).where(MusicVideo.artist_id == loser.id)).all():
        v.artist_id = survivor.id
    db.flush()

    # albums: the same album (same mbid, or the same title with no contradicting mbid) folds; the rest move
    s_albums = db.scalars(select(Album).where(Album.artist_id == survivor.id)).all()
    moved = merged = blocked = 0
    tracks_changed = False
    for la in db.scalars(select(Album).where(Album.artist_id == loser.id)).all():
        match = None
        for sa in s_albums:
            if la.mbid is not None and sa.mbid is not None:
                if la.mbid == sa.mbid:
                    match = sa
                    break
                continue
            if _norm(la.title) == _norm(sa.title):
                match = sa
                break
        if match is not None:
            try:
                album_result = fold_album(db, match, la)
            except AlbumFoldBlocked as exc:
                exc.journal(db)
                blocked += 1
            else:
                tracks_changed |= album_result["tracks_changed"]
                merged += 1
                continue
        if not same_name and not la.credited_as:
            la.credited_as = loser.name
        la.artist_id = survivor.id
        s_albums.append(la)
        moved += 1
    db.flush()

    # aliases and merge records that pointed AT the loser now point at the survivor (a cascade would delete them)
    aliases = db.execute(update(ArtistAlias).where(ArtistAlias.target_artist_id == loser.id)
                         .values(target_artist_id=survivor.id)).rowcount or 0
    merges = db.execute(update(ArtistMerge).where(ArtistMerge.target_artist_id == loser.id)
                        .values(target_artist_id=survivor.id)).rowcount or 0
    alias_made = False
    if not same_name:
        keep_mbid = ids.get("mbid") if survivor.mbid != ids.get("mbid") else None
        artist_merge._upsert_alias(db, target_id=survivor.id, source_name=loser.name, source_mbid=keep_mbid)
        alias_made = True
    collections = move_collection_items(db, "artist", survivor.id, loser.id)

    summary = {"albums_moved": moved, "albums_merged": merged, "album_fold_blocked": blocked, "alias_made": alias_made,
               "aliases_repointed": aliases, "merge_records_repointed": merges,
               "releases_moved": len(releases), "collections_moved": collections,
               "tracks_changed": tracks_changed}
    journal(db, "artist", survivor.id, loser.id, loser_name=loser.name, loser_ids=ids, locks=locks, art=art, **summary)
    db.flush()
    db.expire_all()
    db.execute(delete(Artist).where(Artist.id == loser.id))
    db.flush()
    return summary


def _ready_track_files(db: Session, track_ids) -> int:
    from app.models.media_file import MediaFile, MediaKind, ScanState

    return db.scalar(select(func.count()).select_from(MediaFile).where(
        MediaFile.kind == MediaKind.track, MediaFile.scan_state == ScanState.ready,
        MediaFile.ref_id.in_(track_ids))) or 0


def track_rank(db: Session, t) -> tuple:
    """Survivor order for tracks: more ready files, an MBID, the oldest, the lowest id."""
    created = t.created_at.replace(tzinfo=None) if t.created_at else datetime.max
    return (-_ready_track_files(db, [t.id]), t.mbid is None, created, str(t.id))


def album_rank(db: Session, a) -> tuple:
    from app.models.music import Track

    ready = _ready_track_files(db, select(Track.id).where(Track.album_id == a.id))
    created = a.created_at.replace(tzinfo=None) if a.created_at else datetime.max
    return (-ready, a.mbid is None, created, str(a.id))


def artist_rank(db: Session, a) -> tuple:
    """Survivor order for artists (spec v2 3.2): a Lidarr id, more ready files, an MBID, the oldest, the lowest id."""
    from app.models.music import Album, Track

    ready = _ready_track_files(db, select(Track.id).join(Album, Album.id == Track.album_id).where(Album.artist_id == a.id))
    created = a.created_at.replace(tzinfo=None) if a.created_at else datetime.max
    return (a.lidarr_id is None, -ready, a.mbid is None, created, str(a.id))
