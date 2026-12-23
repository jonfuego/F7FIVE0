"""Read-only catalog evidence for the Library Health possible duplicates list."""
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Series
from app.services import app_settings, fold
from app.services.movie_versions import _normalize_title


_ANNOTATION = re.compile(r"(?:\(([^()]*)\)|\[([^\[\]]*)\])$")


def _title_key(title: str) -> str:
    # Extra equivalences are report evidence, not a reason to broaden the
    # legacy movie fold or rewrite original catalog titles.
    title = title.casefold().rstrip()
    while suffix := _ANNOTATION.search(title):
        tag = (suffix[1] or suffix[2] or "").strip()
        if not (re.fullmatch(r"[12][0-9]{3}", tag) or tag.endswith(" edition")):
            break
        title = title[:suffix.start()].rstrip()
    return _normalize_title("".join(c for c in title if not unicodedata.category(c).startswith("P")))


@dataclass(frozen=True, slots=True)
class Candidate:
    id: UUID
    kind: Literal["movie", "series", "artist", "album"]
    title: str
    reason: Literal["title_only", "active_undo"] = "title_only"
    year: int | None = None
    artist: str | None = None

    def sort_key(self) -> tuple:
        return self.kind, (self.artist or "").casefold(), _title_key(self.title), self.year or 0, self.id


def _file_owners(kind: MediaKind):
    # A recorded owner still owns its file when the file goes missing or fails probing.
    return select(MediaFile.ref_id).where(MediaFile.kind == kind)


def candidates(db: Session) -> Iterator[Candidate]:
    """Return one row per candidate, not every possible pair in a title bucket.

    Use normalized names and the catalog's file ownership (including
    episode/track ownership), not filesystem probes.
    External ID disagreements are not screened out: a common title is weak
    evidence precisely because different releases can share it.
    """
    movie_owned = Movie.id.in_(_file_owners(MediaKind.movie))
    movies = db.execute(select(Movie.id, Movie.title, Movie.year, Movie.radarr_id, movie_owned)
                        .where(Movie.year > 0, or_(movie_owned, Movie.radarr_id.is_not(None))))
    movie_groups = defaultdict(list)
    for row in movies:
        key = _title_key(row.title)
        if key:
            movie_groups[key, row.year].append(row)
    for group in movie_groups.values():
        owned = sum(row[4] for row in group)
        # Section v2 §5 also covers a file-less Radarr entry beside a scan row.
        scan_owner = any(row[4] and row.radarr_id is None for row in group)
        fileless_arr = len(group) > owned
        for row in group:
            if (row[4] and (owned > 1 or (row.radarr_id is None and fileless_arr))) or (not row[4] and scan_owner):
                yield Candidate(row.id, "movie", row.title, year=row.year)

    series_owners = select(Episode.series_id).where(Episode.id.in_(_file_owners(MediaKind.episode)))
    album_owners = select(Track.album_id).where(Track.id.in_(_file_owners(MediaKind.track)))
    artist_owners = select(Album.artist_id).where(Album.id.in_(album_owners))
    for kind, statement in (
        ("series", select(Series.id, Series.title).where(Series.id.in_(series_owners))),
        ("artist", select(Artist.id, Artist.name).where(Artist.id.in_(artist_owners))),
    ):
        groups = defaultdict(list)
        for row_id, title in db.execute(statement):
            key = _title_key(title)
            if key:
                groups[key].append((row_id, title))
        for group in groups.values():
            if len(group) > 1:
                for row_id, title in group:
                    yield Candidate(row_id, kind, title)

    # Current manual-merge records are the source of truth for undo. A mere
    # entry in the journal is not enough, and a lone moved album is not a collision.
    undo_albums = {str(record_id): set(moved) for record_id, moved in fold.active_album_undos(db)}
    active_ids = set().union(*undo_albums.values())
    album_owned = Album.id.in_(album_owners).label("has_files")
    albums = select(Album.id, Album.artist_id, Album.title, Album.mbid, Artist.name, album_owned).join(Artist)
    album_groups = defaultdict(list)
    undo_groups = defaultdict(list)
    album_rows = {}
    for row in db.execute(albums):
        if active_ids:
            album_rows[str(row.id)] = row
            if key := _normalize_title(row.title):
                undo_groups[row.artist_id, key].append(row)
        if row.has_files and (key := _title_key(row.title)):
            album_groups[row.artist_id, key].append(row)

    # A refused path/MBID fold can span artists or titles. Read its journal
    # evidence only while both albums exist and the named undo is still active.
    blocked_ids = set()
    if undo_albums:
        entries = (app_settings.get(db, fold.JOURNAL_KEY) or {}).get("entries", [])
        for entry in entries:
            if entry.get("kind") != "album_fold_blocked":
                continue
            pair = {entry.get("survivor"), entry.get("loser")}
            if len(pair) == 2 and pair <= album_rows.keys() and any(
                pair & undo_albums.get(record_id, set()) for record_id in entry.get("record_ids", [])
            ):
                blocked_ids.update(pair)

    for group in undo_groups.values():
        if len(group) < 2:
            continue
        identifiers = Counter(row.mbid for row in group)
        active = Counter(row.mbid for row in group if str(row.id) in active_ids)
        for row in group:
            # Both albums in a compatible collision are reported, even when
            # only one is named by undo. Distinct non-null MBIDs cannot fold.
            if row.mbid is None:
                blocked = str(row.id) in active_ids or bool(active)
            else:
                blocked = bool(active[None] or active[row.mbid] - (str(row.id) in active_ids)
                               or (str(row.id) in active_ids and (identifiers[None] or identifiers[row.mbid] > 1)))
            if blocked:
                blocked_ids.add(str(row.id))

    for group in album_groups.values():
        if len(group) > 1:
            for row in group:
                if str(row.id) not in blocked_ids:
                    yield Candidate(row.id, "album", row.title, artist=row.name)
    for album_id in blocked_ids:
        row = album_rows[album_id]
        yield Candidate(row.id, "album", row.title, "active_undo", artist=row.name)