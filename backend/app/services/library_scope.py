"""Which library a row lives in, and the one rule that keeps libraries apart.

A movie, series, artist, album or track has no library column. Its library is
the set of `media_files.library_id` of the files it owns (null means "not
stamped yet": unknown, treated as compatible). The folder scan keeps rows of
different libraries apart (`scan_library._match_movie`, Jon's 2026-10-18 rule:
a copy in another library is a separate entry). The *arr details stage and
every fold must do the same, so a Radarr, Sonarr or Lidarr record only meets
rows of ITS library (spec v1 6.1 step 2 and 4, v2 3.1):

- the library of an *arr record is the library whose folder holds the paths it reports (the same lookup the scan
  stamps files with), else an explicit `arr_library_map` root; only libraries of the app's own kind count (Radarr
  movies, Sonarr TV, Lidarr music), so a folder or a mapping of another kind never resolves a record. Unknown means
  no limit in an install with one library of that kind (or none), which behaves as before. With two or more
  libraries of the kind, a record whose library cannot be identified is DEFERRED (`resolve_record_library`): it is
  not matched at all, no details are attached, no row is made, and it is counted and reported with the path that did
  not map. The next sync retries it. A Lidarr merge alias is no way around this: the alias target goes through the
  same scope (sync `_upsert_artist`, the scan's `_import_one_track`);
- a row that owns a file at a reported path counts only when that file is in
  the record's library;
- a row found by an external id counts only when it is present in the record's
  library or owns no file at all;
- a title-only match counts only when the row has no file in another library;
- a fold never merges rows whose files sit in more than one library;
- a TV or music parent that already spans two libraries (made before this rule) is never chosen for a library
  by id, path or title: the scan and the *arr details stage leave it exactly as it is, make a library-local row
  for what they find, and report the shared row (`shared_notes`). Nothing splits or moves it.
"""
from __future__ import annotations

import uuid
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind
from app.services import arr_library_map, library_folders
from app.services.path_map import translate as translate_path

Libs = set  # a set of non-null library ids


def _app_kind(app: str) -> Optional[str]:
    return arr_library_map.APP_KIND.get(app)


def record_library(db: Session, app: str, paths: Iterable[Optional[str]]) -> Optional[uuid.UUID]:
    """The library an *arr record belongs to, from the paths it reports (a file, its folder, its root).
    Only libraries of the app's own kind count (Radarr movies, Sonarr TV, Lidarr music): a folder of another kind
    never resolves a record, and neither does a root mapping that points at a library of another kind.
    None when no path says (no limit, or unresolved: see `resolve_record_library`)."""
    from app.models.library import Library, LibraryKind

    cleaned = [p for p in paths if p]
    if not cleaned:
        return None
    kind = _app_kind(app)
    for p in cleaned:
        lib = library_folders.library_for_path(db, translate_path(p, db) or p, kind=kind)
        if lib is not None:
            return lib
    mapped = arr_library_map.get_map(db, app)
    if mapped:
        of_kind = None if kind is None else set(db.scalars(select(Library.id).where(Library.kind == LibraryKind(kind))).all())
        for p in cleaned:
            target = arr_library_map._norm(translate_path(p, db) or p)
            best_id, best_len = None, -1
            for root, lib_id in mapped.items():
                if (target == root or target.startswith(root + "\\")) and len(root) > best_len:
                    try:
                        parsed = uuid.UUID(str(lib_id))
                    except (ValueError, TypeError):
                        continue
                    if of_kind is not None and parsed not in of_kind:
                        continue
                    best_id, best_len = parsed, len(root)
            if best_id is not None:
                return best_id
    return None


def kind_library_count(db: Session, app: str) -> int:
    """How many libraries hold the kind of media this *arr app owns (Radarr movies, Sonarr TV, Lidarr music)."""
    from sqlalchemy import func

    from app.models.library import Library, LibraryKind

    kind = arr_library_map.APP_KIND.get(app)
    if kind is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(Library).where(Library.kind == LibraryKind(kind))) or 0)


def resolve_record_library(
    db: Session, app: str, paths: Iterable[Optional[str]],
) -> tuple[Optional[uuid.UUID], Optional[str]]:
    """(library, why_unresolved) for an *arr record.

    The library is `record_library`'s answer. `why_unresolved` is set only when no library could be identified
    AND the install has more than one library of the app's kind: then the record must be deferred, because
    "no limit" would let it meet rows of every library. In an install with one library of the kind (or none) the
    answer stays (None, None): that one library is the scope, as before. The text names the reported paths so
    the folder or the root mapping can be fixed; the next sync retries the record on its own."""
    paths = list(paths)
    library = record_library(db, app, paths)
    if library is not None or kind_library_count(db, app) < 2:
        return library, None
    seen: list[str] = []
    for p in paths:
        if p and p not in seen:
            seen.append(p)
    shown = "; ".join(f"'{p}'" for p in seen[:3]) if seen else "no path reported"
    wrong = _wrong_kind_note(db, app, seen[:3])
    return None, (f"deferred: its library cannot be identified ({shown} is in no library folder and no "
                  f"{app.capitalize()} root mapping covers it{wrong}); fix the library folders or the root mapping, "
                  f"the next sync retries it")


def _wrong_kind_note(db: Session, app: str, paths: list[str]) -> str:
    """When a reported path sits under a library folder of ANOTHER kind (a Radarr path under a TV folder), say
    so: that folder does not count for this app, and it is the likeliest thing to fix. Empty when none does."""
    from app.models.library import Library

    kind = _app_kind(app)
    notes: list[str] = []
    for p in paths:
        lib_id = library_folders.library_for_path(db, translate_path(p, db) or p)
        lib = db.get(Library, lib_id) if lib_id is not None else None
        if lib is not None and kind is not None and lib.kind.value != kind:
            notes.append(f"'{p}' is under the folder of {lib.name!r}, a {lib.kind.value} library that "
                         f"{app.capitalize()} cannot use")
    return "; " + "; ".join(notes) if notes else ""


def _libs(db: Session, kind: MediaKind, ref_clause) -> Libs:
    return {lib for lib in db.scalars(
        select(MediaFile.library_id).where(MediaFile.kind == kind, ref_clause).distinct()
    ).all() if lib is not None}


def movie_libs(db: Session, movie_id) -> Libs:
    return _libs(db, MediaKind.movie, MediaFile.ref_id == movie_id)


def series_libs(db: Session, series_id) -> Libs:
    from app.models.tv import Episode

    return _libs(db, MediaKind.episode, MediaFile.ref_id.in_(select(Episode.id).where(Episode.series_id == series_id)))


def track_libs(db: Session, track_id) -> Libs:
    return _libs(db, MediaKind.track, MediaFile.ref_id == track_id)


def album_libs(db: Session, album_id) -> Libs:
    from app.models.music import Track

    return _libs(db, MediaKind.track, MediaFile.ref_id.in_(select(Track.id).where(Track.album_id == album_id)))


def artist_libs(db: Session, artist_id) -> Libs:
    from app.models.music import Album, Track

    return _libs(db, MediaKind.track, MediaFile.ref_id.in_(
        select(Track.id).join(Album, Album.id == Track.album_id).where(Album.artist_id == artist_id)))


LIBS_OF = {"movie": movie_libs, "series": series_libs, "track": track_libs, "album": album_libs, "artist": artist_libs}


def owner_in_library(owner: MediaFile, library: Optional[uuid.UUID]) -> bool:
    """A file found at a reported path counts when it is stamped with the record's library (or not stamped)."""
    return library is None or owner.library_id is None or owner.library_id == library


def present_in(libs: Libs, library: Optional[uuid.UUID]) -> bool:
    """Found by an external id: the row has a file in the record's library, or no file at all."""
    return library is None or not libs or library in libs


def only_in(libs: Libs, library: Optional[uuid.UUID]) -> bool:
    """Found by title alone: the row has no file in another library."""
    return library is None or not libs or libs <= {library}


def spans(libs: Libs) -> bool:
    """True when a row's files sit in more than one library (a parent made before the per-library rule)."""
    return len(libs) > 1


_SHARED_LABEL = {"series": "TV series", "artist": "artist", "album": "album"}


def library_names(db: Session, libs: Libs) -> str:
    from app.models.library import Library

    names = {lib_id: name for lib_id, name in db.execute(select(Library.id, Library.name)).all()}
    return ", ".join(sorted(names.get(lib, str(lib)) for lib in libs))


def shared_why(db: Session, kind: str, row_id, label: Optional[str], libs: Libs) -> str:
    """One sentence naming a shared row and its libraries, for scan warnings and *arr conflict samples."""
    return (f"{_SHARED_LABEL.get(kind, kind)} {label!r} ({row_id}) has files in {len(libs)} libraries "
            f"({library_names(db, libs)}); it stays one row, and new files and details go to a row of one library")


def shared_parents(db: Session, kind: str) -> dict:
    """{row id: its library ids} for every series, artist or album whose files sit in more than one library.
    One query per kind; files with no library stamp say nothing."""
    from app.models.music import Album, Track
    from app.models.tv import Episode

    if kind == "series":
        stmt = select(Episode.series_id, MediaFile.library_id).join(
            MediaFile, (MediaFile.kind == MediaKind.episode) & (MediaFile.ref_id == Episode.id))
    elif kind == "album":
        stmt = select(Track.album_id, MediaFile.library_id).join(
            MediaFile, (MediaFile.kind == MediaKind.track) & (MediaFile.ref_id == Track.id))
    elif kind == "artist":
        stmt = select(Album.artist_id, MediaFile.library_id).select_from(Album).join(
            Track, Track.album_id == Album.id).join(
            MediaFile, (MediaFile.kind == MediaKind.track) & (MediaFile.ref_id == Track.id))
    else:
        raise ValueError(kind)
    by_row: dict = {}
    for row_id, lib in db.execute(stmt.where(MediaFile.library_id.is_not(None)).distinct()).all():
        by_row.setdefault(row_id, set()).add(lib)
    return {rid: libs for rid, libs in by_row.items() if spans(libs)}


def shared_notes(db: Session, kind: str, shared: Optional[dict] = None, cap: int = 20) -> list[str]:
    """Report lines for the shared rows of `kind` (at most `cap`, then one line with the rest)."""
    from app.models.music import Album, Artist
    from app.models.tv import Series

    shared = shared_parents(db, kind) if shared is None else shared
    if not shared:
        return []
    model, attr = {"series": (Series, "title"), "artist": (Artist, "name"), "album": (Album, "title")}[kind]
    labelled = sorted(
        ((getattr(row, attr), str(row.id), shared[row.id])
         for row in db.scalars(select(model).where(model.id.in_(list(shared)))).all()),
        key=lambda t: (str(t[0]).lower(), t[1]))
    notes = [shared_why(db, kind, rid, label, libs) for label, rid, libs in labelled[:cap]]
    if len(labelled) > cap:
        notes.append(f"{len(labelled) - cap} more {_SHARED_LABEL[kind]} rows span libraries")
    return notes
