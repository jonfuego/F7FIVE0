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
