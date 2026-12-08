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

from sqlalchemy import delete, select, update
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
