"""Persistent migration guard for mounted but unexpectedly empty library roots."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.services import app_settings, library_folders
from app.services.path_map import translate

PREFIX = "folder_base_baseline:"


def _under(path: str, root: str) -> bool:
    p, r = library_folders._key(path), library_folders._key(root)
    return p == r or p.startswith(r + "\\")


def prepare(db: Session, kind: str) -> dict[str, tuple[LibraryFolder, dict, set[str]]]:
    """Snapshot existing ready files BEFORE any scanning or batch commit.

    Files under nested roots count only for the longest matching root. A lost
    or stale setting is rebuilt from the database rather than assumed healthy.
    """
    rows = db.scalars(select(LibraryFolder).join(Library).where(
        Library.kind == LibraryKind(kind))).all()
    roots = [(row, translate(row.path, db) or row.path) for row in rows]
    known: dict[str, set[str]] = {str(row.id): set() for row, _ in roots}
    media_kind = {"movies": MediaKind.movie, "tv": MediaKind.episode,
                  "music": MediaKind.track}[kind]
    for mf in db.scalars(select(MediaFile).where(
        MediaFile.kind == media_kind, MediaFile.scan_state == ScanState.ready)):
        matches = [(len(library_folders._key(prefix)), row) for row, prefix in roots
                   if _under(mf.path or "", prefix)]
        if matches:
            _, owner = max(matches, key=lambda item: item[0])
            known[str(owner.id)].add(library_folders._key(mf.path))
    out = {}
    for row, _ in roots:
        key = PREFIX + str(row.id)
        stored = app_settings.get(db, key)
        if (not stored or stored.get("path_key") != library_folders._key(row.path)
                or stored.get("state") not in ("healthy", "unproven")
                or not isinstance(stored.get("known_ready"), int)):
            count = len(known[str(row.id)])
            stored = {"state": "unproven" if count else "healthy",
                      "known_ready": count, "since": datetime.now(timezone.utc).isoformat(),
                      "path": row.path, "path_key": library_folders._key(row.path)}
            app_settings.put(db, key, stored)
        elif stored.get("path") != row.path:
            stored = {**stored, "path": row.path}
            app_settings.put(db, key, stored)
        out[library_folders._key(row.path)] = (row, stored, known[str(row.id)])
    return out


def allow_missing(db: Session, root: str, seen: set[str], stats, baselines: dict) -> bool:
    item = baselines.get(library_folders._key(root))
    if item is None:  # env-only installations without folder rows
        return True
    row, state, known_paths = item
    if state["state"] == "healthy":
        return True
    seen_keys = {library_folders._key(p) for p in seen}
    found = len(known_paths & seen_keys)
    threshold = (state["known_ready"] + 1) // 2
    if found < threshold:
        # Parser rejection does not prove a file is missing. Test existence of
        # known ready files the parser did not emit before allowing the flip.
        exists = sum(os.path.exists(p) for p in known_paths - seen_keys)
        if found + exists < threshold:
            warning = (f"Found {found} of {state['known_ready']} known files under {root}; "
                       "not marking the rest missing. Check the folder is mounted.")
            stats.warnings.append(warning)
            return False
    state = {**state, "state": "healthy"}
    app_settings.put(db, PREFIX + str(row.id), state)
    return True
