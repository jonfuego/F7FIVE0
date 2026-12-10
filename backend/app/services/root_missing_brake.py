"""Persistent migration guard for mounted but unexpectedly empty library roots."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.services import app_settings, library_folders
from app.services.path_map import translate

PREFIX = "folder_base_baseline:"
_MEDIA_KIND = {"movies": MediaKind.movie, "tv": MediaKind.episode, "music": MediaKind.track}
Baseline = tuple[LibraryFolder, dict, dict[str, str]]


def _valid(state: dict | None, path_key: str) -> bool:
    if not state or state.get("path_key") != path_key or state.get("state") not in ("healthy", "unproven"):
        return False
    ids = state.get("known_ready_ids")
    return (isinstance(ids, list) and all(isinstance(i, str) for i in ids)
            and len(set(ids)) == len(ids) == state.get("known_ready"))


def prepare(db: Session, kind: str) -> dict[str, Baseline]:
    """Snapshot ready IDs once and resolve only original members before each walk."""
    return _baselines(db, kind, for_scan=True)


def initialize_saved(db: Session) -> None:
    """Snapshot newly configured roots in the folder-save transaction."""
    for kind in _MEDIA_KIND:
        _baselines(db, kind, for_scan=False)


def _baselines(db: Session, kind: str, *, for_scan: bool) -> dict[str, Baseline]:
    rows = db.scalars(select(LibraryFolder).join(Library).where(
        Library.kind == LibraryKind(kind)).order_by(
        Library.sort_order, Library.created_at, LibraryFolder.created_at, LibraryFolder.path)).all()
    states: dict[UUID, dict] = {}
    snapshots: dict[UUID, list[str]] = {}
    members: dict[UUID, set[str]] = {}
    for row in rows:
        state = app_settings.get(db, PREFIX + str(row.id))
        if state is None or not _valid(state, library_folders._key(row.path)):
            snapshots[row.id] = []
        else:
            states[row.id] = state
            if for_scan and state["state"] == "unproven":
                members[row.id] = set(state["known_ready_ids"])
    paths: dict[UUID, dict[str, str]] = {row.id: {} for row in rows}
    if snapshots or members:
        # Longest root owns a file even when that root needs no baseline work.
        prefixes = sorted(
            ((library_folders._key(p), row.id) for row in rows
             for p in {row.path, translate(row.path, db) or row.path}),
            key=lambda item: len(item[0]), reverse=True,
        )
        media = select(MediaFile.id, MediaFile.path, MediaFile.scan_state).where(MediaFile.kind == _MEDIA_KIND[kind])
        if not members:
            media = media.where(MediaFile.scan_state == ScanState.ready)
        for file_id, path, scan_state in db.execute(media):
            path_key = library_folders._key(path)
            for prefix, owner in prefixes:
                if path_key != prefix and not path_key.startswith(prefix + "\\"):
                    continue
                id_text = str(file_id)
                if owner in snapshots and scan_state == ScanState.ready:
                    snapshots[owner].append(id_text)
                    if for_scan:
                        paths[owner][path_key] = path
                elif id_text in members.get(owner, ()):
                    paths[owner][path_key] = path
                break
    out = {}
    for row in rows:
        path_key = library_folders._key(row.path)
        key = PREFIX + str(row.id)
        if row.id in snapshots:
            ids = sorted(snapshots[row.id])
            stored = {"state": "unproven" if ids else "healthy", "known_ready": len(ids),
                      "known_ready_ids": ids, "since": datetime.now(timezone.utc).isoformat(),
                      "path": row.path, "path_key": path_key}
            app_settings.put(db, key, stored)
        else:
            stored = states[row.id]
            if stored.get("path") != row.path:
                stored = {**stored, "path": row.path}
                app_settings.put(db, key, stored)
        out.setdefault(path_key, (row, stored, paths[row.id]))
    return out


def allow_missing(db: Session, root: str, seen: set[str], stats, baselines: dict[str, Baseline]) -> bool:
    item = baselines.get(library_folders._key(root))
    if item is None:  # env-only installations without folder rows
        return True
    row, state, known_paths = item
    if state["state"] == "healthy":
        return True
    seen_keys = {library_folders._key(p) for p in seen}
    found = len(known_paths.keys() & seen_keys)
    threshold = (state["known_ready"] + 1) // 2
    if found < threshold:
        # Parser rejection does not prove a file is missing. Test existence of
        # original members the parser did not emit, using their actual paths.
        exists = sum(os.path.exists(known_paths[p]) for p in known_paths.keys() - seen_keys)
        if found + exists < threshold:
            warning = (f"Found {found} of {state['known_ready']} known files under {root}; "
                       "not marking the rest missing. Check the folder is mounted.")
            stats.warnings.append(warning)
            return False
    state = {**state, "state": "healthy"}
    app_settings.put(db, PREFIX + str(row.id), state)
    return True
