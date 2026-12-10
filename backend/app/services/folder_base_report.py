"""Read-only first-scan inventory shared by the scanner and dry-run CLI."""
import os
from collections import defaultdict
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Series
from app.services import app_settings, library_folders
from app.services.path_key import arr_path_key, path_key
from app.services.path_map import translate
from app.services.range_response import ensure_under_roots

MEDIA_KINDS = {"movies": MediaKind.movie, "tv": MediaKind.episode, "music": MediaKind.track}
REPORT = "folder_base_report:"
ADOPTED = "folder_base_adopted:"
COUNTS = ("matched", "kept", "missing", "new", "duplicates", "unavailable")
SAMPLE_LIMIT = 20


def arr_linked(kind: MediaKind):
    """SQL predicate for media-file owners with *arr identity."""
    if kind == MediaKind.movie:
        refs = select(Movie.id).where(Movie.radarr_id.is_not(None))
    elif kind == MediaKind.episode:
        refs = select(Episode.id).join(Series).where(Series.sonarr_id.is_not(None))
    elif kind == MediaKind.track:
        refs = select(Track.id).join(Album).join(Artist).where(Artist.lidarr_id.is_not(None))
    else:
        return false()
    return MediaFile.ref_id.in_(refs.correlate(None))


def exists_under_root(db: Session, path: str, root: str) -> bool:
    """Do not let a stored media path cause a stat outside this library root."""
    try:
        resolved = ensure_under_roots(Path(translate(path, db) or path), [Path(translate(root, db) or root)])
    except HTTPException:
        return False
    return resolved.exists()


def _discover(kind, root):
    from app.services import scan_library as scan

    if kind == "movies":
        yield from ((item.path, item.tmdb_id) for item in scan.discover_movies(root))
    elif kind == "tv":
        for show_name in scan.show_folders(root):
            tmdb_id = scan.parse_tmdb_tag(show_name)
            for item in scan.discover_show(os.path.join(root, show_name)):
                yield item.path, tmdb_id
    else:
        yield from ((item.path, item.track_mbid) for item in scan.discover_music(root))


def build(db: Session, kind: str) -> dict:
    """Inventory configured roots. Missing is an observation, not authorization
    to change file state. Offline roots are not evidence of a missing file.
    """

    roots = [(root, path_key(translate(root, db) or root))
             for root in library_folders.folders(db, kind)]
    roots.sort(key=lambda item: len(item[1]), reverse=True)
    reachable = {root for root, _ in roots if os.path.isdir(root)}
    walked = {}
    for root, _ in roots:
        if root in reachable:
            for path, external_id in _discover(kind, root):
                walked.setdefault(arr_path_key(db, path), (path, external_id))

    counts = dict.fromkeys((*COUNTS, "unparsed"), 0)
    samples: dict[str, list] = {category: [] for category in counts}

    def record(category, example):
        counts[category] += 1
        if len(samples[category]) < SAMPLE_LIMIT:
            samples[category].append(example)

    known = defaultdict(list)
    owner_id = Episode.series_id if kind == "tv" else MediaFile.ref_id
    media_kind = MEDIA_KINDS[kind]
    files = select(MediaFile.path, owner_id, MediaFile.scan_state, arr_linked(media_kind)).where(
        MediaFile.kind == media_kind).order_by(MediaFile.path)
    if kind == "tv":
        files = files.outerjoin(Episode, Episode.id == MediaFile.ref_id)
    for path, entity_id, state, linked in db.execute(files):
        key = arr_path_key(db, path)
        root = next((root for root, prefix in roots if key.startswith(prefix + "\\")), None)
        if root is None:
            continue
        known[key].append(entity_id)
        if key in walked or state == ScanState.missing:
            continue
        if root not in reachable:
            record("unavailable", path)
        elif exists_under_root(db, path, root):
            record("kept" if linked else "unparsed", path)
        else:
            record("missing", path)

    # Without an *arr call we can only predict folds with evidence already on
    # disk/in the database. Never infer a fold from a name or year.
    entity, model, fields, external_field = {
        "movies": ("movie", Movie, ("radarr_id", "tmdb_id", "imdb_id"), "tmdb_id"),
        "tv": ("series", Series, ("sonarr_id", "tmdb_id", "tvdb_id"), "tmdb_id"),
        "music": ("track", Track, ("mbid",), "mbid"),
    }[kind]
    external_ids = defaultdict(set)
    column = getattr(model, external_field)
    wanted = sorted({external for _, external in walked.values() if external})
    for offset in range(0, len(wanted), 500):
        for row_id, value in db.execute(select(model.id, column).where(column.in_(wanted[offset:offset + 500]))):
            external_ids[value].add(row_id)
    candidates = set()
    for key, (path, external_id) in sorted(walked.items()):
        owners = known.get(key, ())
        record("matched" if owners else "new", path)
        ids = {owner for owner in owners if owner is not None}
        ids.update(external_ids.get(external_id, ()))
        if len(ids) < 2:
            continue
        rows = [row for ref in ids if (row := db.get(model, ref)) is not None]
        if external_id and any(getattr(row, external_field) not in (None, external_id) for row in rows):
            continue
        if len(rows) < 2 or any(len({v for row in rows if (v := getattr(row, field)) is not None}) > 1
                                for field in fields):
            continue
        group = tuple(sorted(str(row.id) for row in rows))
        if group not in candidates:
            candidates.add(group)
            record("duplicates", {"path": path, "entity": entity, "row_ids": list(group)})
    return {**counts, "samples": samples}


def capture(db: Session, kind: str) -> None:
    if (kind in MEDIA_KINDS and app_settings.get(db, ADOPTED + kind) is None
            and app_settings.get(db, REPORT + kind) is None):
        app_settings.put(db, REPORT + kind, build(db, kind))
        db.commit()


def summaries(db: Session) -> dict:
    """Only counts go to Scans; the dry-run CLI can show sample paths."""
    return {kind: {key: report[key] for key in COUNTS}
            for kind in MEDIA_KINDS if (report := app_settings.get(db, REPORT + kind)) is not None}


def finish(db: Session, kinds: list[str]) -> None:
    """Mark completed folder stages after details had its turn. This marker
    never gates details or the independently persistent root brake.
    """
    from app.services import scan_status

    status = scan_status.read(db)["libraries"]
    changed = False
    for kind in kinds:
        if (status.get(kind, {}).get("state") == "done"
                and app_settings.get(db, ADOPTED + kind) is None
                and app_settings.get(db, REPORT + kind) is not None):
            app_settings.put(db, ADOPTED + kind, {"adopted": True})
            changed = True
    if changed:
        db.commit()