"""Jon's decisions of 2026-12-13 on the two review blockers and the reporting finding (HQ f7-unresolved-arr-library).

1. An artist merge alias gets the same library scope and deferral as any other Lidarr match. An unresolved Lidarr
   record is deferred even when an alias exists; an alias whose target has files in another library (or in two) is
   refused and reported, and a row of the record's own library is used or made instead; a same-library alias works.
   The folder scan's alias path is held to the same check and reports the alias it did not use.
2. Each *arr app is tied only to libraries of its own kind (Radarr -> movies, Sonarr -> TV, Lidarr -> music): a folder
   of another kind never resolves a record, and a path only under such a folder is unresolved (deferred in an install
   with several libraries of the kind). `record_library` and `library_for_path(kind=)` apply the same limit.
3. Every deferred or refused item is identifiable in the sync report: counts, names and paths, past the 20-sample cap.

Synthetic rows on the in-memory database; nothing here reads a live library.
"""
from __future__ import annotations

import logging
import os

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, ArtistAlias, Track
from app.services import arr_library_map, ffprobe, library_folders, library_scope, scan_library, sync

MA, MB = r"\\nas\media\Movies", r"\\nas\media\Movies4K"
TA, TB = r"\\nas\media\TV", r"\\nas\media\TV4K"
UA, UB = r"\\nas\media\Music", r"\\nas\media\Music2"
LOST_U = r"\\nas\media\NewMusic"
SHOWS = r"\\nas\media\Shows"
FILMS = r"\\nas\media\Films"
MBID_X = "11111111-1111-4111-8111-111111111111"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key", "tmdb_api_key"):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    monkeypatch.setattr(settings, "art_root", tmp_path / "art")
    for name in ("schedule_enrich_movie", "schedule_enrich_artist", "schedule_enrich_album"):
        monkeypatch.setattr(scan_library.scheduler, name, lambda *_a, **_k: None)

    def probe(path, timeout=30.0):
        if not os.path.exists(path):
            return None
        return ffprobe.ProbeResult(
            container="flac", size_bytes=os.path.getsize(path), duration_sec=120, bitrate_kbps=1000,
            video_codec=None, audio_codec="flac", audio_channels=2, width=None, height=None)

    monkeypatch.setattr(ffprobe, "probe", probe)


@pytest.fixture()
def system_user(db_session):
    from app.models.user import User
    from app.services.art import SYSTEM_USER_ID
    db_session.add(User(id=SYSTEM_USER_ID, username="system", display_name="System",
                        password_hash="!", role="admin", is_active=False))
    db_session.flush()


def _library(db, name, kind, root, sort_order=0):
    lib = Library(name=name, kind=kind, sort_order=sort_order)
    db.add(lib)
    db.flush()
    db.add(LibraryFolder(library_id=lib.id, path=str(root)))
    db.flush()
    return lib


def _file(db, kind, ref_id, path, lib):
    f = MediaFile(kind=kind, ref_id=ref_id, path=path, library_id=lib.id, scan_state=ScanState.ready)
    db.add(f)
    db.flush()
    return f


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def _music_state(db):
    return (
        sorted((str(a.id), a.name, a.lidarr_id, a.mbid) for a in db.scalars(select(Artist)).all()),
        sorted((str(a.id), str(a.artist_id), a.title, a.mbid) for a in db.scalars(select(Album)).all()),
        sorted((str(t.id), str(t.album_id), t.title) for t in db.scalars(select(Track)).all()),
        sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all()),
        sorted((a.name_key, a.source_mbid, str(a.target_artist_id)) for a in db.scalars(select(ArtistAlias)).all()),
    )


def _movie_state(db):
    return sorted((str(m.id), m.title, m.radarr_id, m.tmdb_id) for m in db.scalars(select(Movie)).all())


# ---------------------------------------------------------------------------
# 2. Each *arr app only meets libraries of its own kind
# ---------------------------------------------------------------------------
@pytest.fixture()
def two_movie_libs_and_a_tv_library(db_session):
    db = db_session
    lib_a = _library(db, "Movies", LibraryKind.movies, MA, 0)
    lib_b = _library(db, "Movies 4K", LibraryKind.movies, MB, 1)
    tv = _library(db, "Wrong kind TV", LibraryKind.tv, SHOWS, 2)
    return lib_a, lib_b, tv


def test_library_for_path_with_a_kind_ignores_folders_of_other_kinds(db_session, two_movie_libs_and_a_tv_library):
    db = db_session
    lib_a, _lib_b, tv = two_movie_libs_and_a_tv_library
    under_tv = SHOWS + r"\Movie (2001)\Movie.mkv"
    assert library_folders.library_for_path(db, under_tv) == tv.id, "the unscoped lookup is what the scan uses"
    assert library_folders.library_for_path(db, under_tv, kind="movies") is None
    assert library_folders.library_for_path(db, MA + r"\Heat\Heat.mkv", kind="movies") == lib_a.id
    assert library_folders.library_for_path(db, MA + r"\Heat\Heat.mkv", kind="tv") is None


def test_a_radarr_path_under_a_tv_folder_is_unresolved_not_the_tv_library(db_session, two_movie_libs_and_a_tv_library):
    """GPT's probe: it used to resolve to the TV library and skip the deferral."""
    db = db_session
    path = SHOWS + r"\Movie (2001)\Movie.mkv"
    assert library_scope.record_library(db, "radarr", [path]) is None
    library, why = library_scope.resolve_record_library(db, "radarr", [path])
    assert library is None and why.startswith("deferred")
    assert path in why and "Wrong kind TV" in why and "tv library" in why, "the report says why the folder did not count"


def test_a_radarr_record_under_a_tv_folder_is_deferred_and_reported_in_a_multi_movie_install(
    db_session, two_movie_libs_and_a_tv_library,
):
    db = db_session
    lib_a, _lib_b, _tv = two_movie_libs_and_a_tv_library
    scan = Movie(title="Heat", year=1995)
    db.add(scan)
    db.flush()
    _file(db, MediaKind.movie, scan.id, MA + r"\Heat (1995)\Heat.mkv", lib_a)
    before = _movie_state(db)
    payload = {"id": 5, "title": "Heat", "year": 1995, "tmdbId": 949, "path": SHOWS + r"\Heat (1995)",
               "rootFolderPath": SHOWS, "movieFile": {"path": SHOWS + r"\Heat (1995)\Heat.mkv"}}

    stats = sync.SyncStats()
    assert sync._upsert_movie(db, payload, stats) is None
    db.flush()

    assert _movie_state(db) == before, "nothing attached, no fold, no new row"
    assert stats.unresolved_library == 1 and stats.conflicts == 1
    assert SHOWS in stats.conflict_samples[0] and "Heat" in stats.conflict_samples[0]


def test_a_sonarr_path_under_a_movie_folder_and_a_lidarr_path_under_a_tv_folder_are_unresolved(db_session):
    db = db_session
    _library(db, "TV", LibraryKind.tv, TA, 0)
    _library(db, "TV 4K", LibraryKind.tv, TB, 1)
    _library(db, "Movies", LibraryKind.movies, MA, 0)
    _library(db, "Music", LibraryKind.music, UA, 0)
    _library(db, "Music 2", LibraryKind.music, UB, 1)
    movie_path, tv_path = MA + r"\Heat\Heat.mkv", TA + r"\Show\S01E01.mkv"
    assert library_scope.resolve_record_library(db, "sonarr", [movie_path])[0] is None
    assert "deferred" in library_scope.resolve_record_library(db, "sonarr", [movie_path])[1]
    assert library_scope.resolve_record_library(db, "lidarr", [tv_path])[0] is None
    assert "deferred" in library_scope.resolve_record_library(db, "lidarr", [tv_path])[1]


def test_a_path_under_both_a_wrong_kind_folder_and_a_right_kind_folder_resolves_to_the_right_kind(db_session):
    db = db_session
    movies = _library(db, "Movies", LibraryKind.movies, r"\\nas\media", 0)
    _library(db, "Movies 4K", LibraryKind.movies, MB, 1)
    _library(db, "TV", LibraryKind.tv, r"\\nas\media\TV", 2)      # the longer folder, of the wrong kind
    assert library_scope.resolve_record_library(db, "radarr", [TA + r"\x.mkv"]) == (movies.id, None)


def test_a_root_mapping_to_a_library_of_another_kind_is_ignored(db_session, two_movie_libs_and_a_tv_library):
    db = db_session
    _lib_a, _lib_b, tv = two_movie_libs_and_a_tv_library
    lost = r"\\nas\media\NewMovies"
    arr_library_map.set_root_library(db, "radarr", lost, tv.id)
    library, why = library_scope.resolve_record_library(db, "radarr", [lost + r"\Heat\Heat.mkv"])
    assert library is None and why.startswith("deferred")
    # A mapping to a library of the app's own kind still resolves.
    lib_a = db.scalar(select(Library).where(Library.name == "Movies"))
    arr_library_map.set_root_library(db, "radarr", lost, lib_a.id)
    assert library_scope.resolve_record_library(db, "radarr", [lost + r"\Heat\Heat.mkv"]) == (lib_a.id, None)


def test_with_one_library_of_the_kind_a_wrong_kind_path_still_matches_as_before(db_session):
    db = db_session
    lib_m = _library(db, "Movies", LibraryKind.movies, MA, 0)
    _library(db, "TV", LibraryKind.tv, SHOWS, 0)
    movie = Movie(title="Heat", year=1995)
    db.add(movie)
    db.flush()
    _file(db, MediaKind.movie, movie.id, MA + r"\Heat (1995)\Heat.mkv", lib_m)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, {"id": 5, "title": "Heat", "year": 1995, "path": SHOWS + r"\Heat"}, stats)
    assert out.id == movie.id and stats.unresolved_library == 0 and stats.conflicts == 0


# ---------------------------------------------------------------------------
# 1. Artist merge aliases get the library check
# ---------------------------------------------------------------------------
@pytest.fixture()
def alias_into_b(db_session):
    """Library A and library B (music). 'Main' lives in B; the alias 'Alias' -> 'Main' was saved by an admin merge."""
    db = db_session
    lib_a = _library(db, "Library A", LibraryKind.music, UA, 0)
    lib_b = _library(db, "Library B", LibraryKind.music, UB, 1)
    target = Artist(name="Main", mbid="main-mbid")
    db.add(target)
    db.flush()
    album = Album(artist_id=target.id, title="Album")
    db.add(album)
    db.flush()
    track = Track(album_id=album.id, title="Song", track_number=1, disc_number=1)
    db.add(track)
    db.flush()
    _file(db, MediaKind.track, track.id, UB + r"\Main\Album\01 Song.flac", lib_b)
    db.add(ArtistAlias(name_key="alias", source_name="Alias", source_mbid="alias-mbid", target_artist_id=target.id))
    db.flush()
    return lib_a, lib_b, target


def _alias_payload(path, lidarr_id=31):
    return {"id": lidarr_id, "artistName": "Alias", "foreignArtistId": "alias-mbid", "path": path}


def test_an_unresolved_lidarr_record_is_deferred_even_when_an_alias_exists(db_session, alias_into_b):
    """GPT's probe, first half: it used to return the alias target and report nothing."""
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    before = _music_state(db)
    stats = sync.SyncStats()

    out = sync._upsert_artist(db, _alias_payload(LOST_U + r"\Alias"), stats)
    db.flush()

    assert out is None and _music_state(db) == before
    assert stats.unresolved_library == 1 and stats.conflicts == 1 and stats.artists_upserted == 0
    assert stats.pending_artists == [] and LOST_U in stats.conflict_samples[0] and "deferred" in stats.conflict_samples[0]


def test_an_alias_into_another_library_is_refused_reported_and_a_local_row_is_made(db_session, alias_into_b):
    """GPT's probe, second half: a Library A record used to attach to the Library B artist."""
    db = db_session
    lib_a, lib_b, target = alias_into_b
    before = _music_state(db)
    stats = sync.SyncStats()

    out = sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), stats)
    db.flush()

    assert out is not None and out.id != target.id and out.lidarr_id == 31
    assert db.get(Artist, target.id).lidarr_id is None and db.get(Artist, target.id).mbid == "main-mbid"
    after = _music_state(db)
    assert after[1:] == before[1:], "the target's albums, tracks, files and the alias are untouched"
    assert _count(db, Artist) == 2
    assert stats.conflicts == 1 and stats.alias_refused == 1 and stats.unresolved_library == 0
    assert stats.left_alone[0]["paths"] == [UA + r"\Alias"]
    sample = stats.conflict_samples[0]
    assert "alias" in sample and "Main" in sample and str(target.id) in sample and "Library B" in sample and "Library A" in sample

    # A rerun finds the local row again and adds nothing.
    again = sync.SyncStats()
    assert sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), again).id == out.id
    db.flush()
    assert _count(db, Artist) == 2 and again.alias_refused == 1


def test_an_alias_into_the_records_own_library_still_works(db_session, alias_into_b):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    stats = sync.SyncStats()

    out = sync._upsert_artist(db, _alias_payload(UB + r"\Alias"), stats)

    assert out.id == target.id and _count(db, Artist) == 1
    assert stats.conflicts == 0 and stats.alias_refused == 0 and stats.artists_upserted == 1
    assert stats.pending_artists == [target.id]


def test_a_name_only_alias_gets_the_same_check(db_session, alias_into_b):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    payload = {"id": 31, "artistName": "Alias", "path": UA + r"\Alias"}      # no MusicBrainz id: matched by name
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, payload, stats)
    assert out.id != target.id and stats.alias_refused == 1
    unmapped = sync.SyncStats()
    assert sync._upsert_artist(db, {**payload, "path": LOST_U + r"\Alias"}, unmapped) is None
    assert unmapped.unresolved_library == 1


def test_an_alias_to_an_artist_with_no_files_is_used_in_any_library(db_session):
    db = db_session
    _library(db, "Library A", LibraryKind.music, UA, 0)
    _library(db, "Library B", LibraryKind.music, UB, 1)
    target = Artist(name="Main", mbid="main-mbid")
    db.add(target)
    db.flush()
    db.add(ArtistAlias(name_key="alias", source_name="Alias", source_mbid="alias-mbid", target_artist_id=target.id))
    db.flush()
    stats = sync.SyncStats()
    assert sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), stats).id == target.id
    assert stats.conflicts == 0


def test_an_alias_to_an_artist_spanning_two_libraries_is_refused_and_the_shared_row_reported(db_session, alias_into_b):
    db = db_session
    lib_a, _lib_b, target = alias_into_b
    album = db.scalar(select(Album).where(Album.artist_id == target.id))
    t2 = Track(album_id=album.id, title="Song 2", track_number=2, disc_number=1)
    db.add(t2)
    db.flush()
    _file(db, MediaKind.track, t2.id, UA + r"\Main\Album\02 Song 2.flac", lib_a)
    stats = sync.SyncStats()

    out = sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), stats)
    db.flush()

    assert out is not None and out.id != target.id
    assert stats.alias_refused == 1 and "Library A" in stats.conflict_samples[0] and "Library B" in stats.conflict_samples[0]


def test_a_refused_alias_finds_the_records_own_row_of_its_library(db_session, alias_into_b):
    db = db_session
    lib_a, _lib_b, target = alias_into_b
    own = Artist(name="Alias", lidarr_id=31)
    db.add(own)
    db.flush()
    album = Album(artist_id=own.id, title="Own Album")
    db.add(album)
    db.flush()
    t = Track(album_id=album.id, title="Own", track_number=1, disc_number=1)
    db.add(t)
    db.flush()
    _file(db, MediaKind.track, t.id, UA + r"\Alias\Own Album\01 Own.flac", lib_a)

    out = sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), sync.SyncStats())

    assert out.id == own.id and _count(db, Artist) == 2


class _Lidarr:
    def __init__(self, root):
        self.files = [{"id": 101, "path": f"{root}\\Alias\\Record\\01 Tune.flac"}]
        self.albums = [{"id": 15, "title": "Record", "foreignAlbumId": "mb-record"}]
        self.tracks = [{"id": 201, "title": "Tune", "trackNumber": "1", "mediumNumber": 1, "hasFile": True,
                        "trackFileId": 101}]

    def list_track_files(self, _id):
        return self.files

    def list_albums(self, _id):
        return self.albums

    def list_tracks(self, _id):
        return self.tracks


def test_albums_and_tracks_of_a_refused_alias_go_to_the_local_row_not_the_target(db_session, alias_into_b):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    stats = sync.SyncStats()

    out = sync._sync_one_artist(db, _Lidarr(UA), _alias_payload(UA + r"\Alias"), stats, throttle=False)
    db.flush()

    assert out is not None and out.id != target.id
    assert [a.title for a in db.scalars(select(Album).where(Album.artist_id == target.id))] == ["Album"]
    assert [a.title for a in db.scalars(select(Album).where(Album.artist_id == out.id))] == ["Record"]

    # An unresolved record with an alias gets no albums or tracks either.
    albums_before = _count(db, Album)
    lost = sync.SyncStats()
    assert sync._sync_one_artist(db, _Lidarr(LOST_U), _alias_payload(LOST_U + r"\Alias", 32), lost, throttle=False) is None
    db.flush()
    assert _count(db, Album) == albums_before and lost.unresolved_library == 1


def test_with_one_music_library_an_alias_is_used_as_before(db_session):
    db = db_session
    lib = _library(db, "Music", LibraryKind.music, UA, 0)
    target = Artist(name="Main", mbid="main-mbid")
    db.add(target)
    db.flush()
    db.add(ArtistAlias(name_key="alias", source_name="Alias", source_mbid="alias-mbid", target_artist_id=target.id))
    db.flush()
    stats = sync.SyncStats()
    assert sync._upsert_artist(db, _alias_payload(LOST_U + r"\Alias"), stats).id == target.id
    assert stats.conflicts == 0 and stats.unresolved_library == 0 and lib is not None


# ---------------------------------------------------------------------------
# 1b. The folder scan's alias path
# ---------------------------------------------------------------------------
@pytest.fixture()
def scan_alias(db_session, tmp_path, system_user, monkeypatch):
    db = db_session
    root_a, root_b = tmp_path / "music-a", tmp_path / "music-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a = _library(db, "Library A", LibraryKind.music, root_a, 0)
    lib_b = _library(db, "Library B", LibraryKind.music, root_b, 1)
    target = Artist(name="Main", mbid=MBID_X)
    db.add(target)
    db.flush()
    album = Album(artist_id=target.id, title="Great Album")
    db.add(album)
    db.flush()
    t = Track(album_id=album.id, title="Song 1", track_number=1, disc_number=1)
    db.add(t)
    db.flush()
    existing = root_b / "Main" / "Great Album (2001)" / "01 - Song 1.flac"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"\0" * 16)
    _file(db, MediaKind.track, t.id, scan_library._store_path(str(existing)), lib_b)
    db.add(ArtistAlias(name_key="alias", source_name="Alias", target_artist_id=target.id))
    db.flush()
    monkeypatch.setattr(scan_library, "read_tags", lambda _p: {"albumartist": "Alias", "album": "Great Album"})
    return root_a, root_b, lib_a, lib_b, target


def _count_tracks_of(db, artist_id):
    return db.scalar(select(func.count()).select_from(Track).where(
        Track.album_id.in_(select(Album.id).where(Album.artist_id == artist_id))))


def _new_song(root, number):
    path = root / "Alias" / "Great Album (2001)" / f"0{number} - Song {number}.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 16)


def test_the_scan_does_not_file_a_library_a_track_under_an_alias_target_of_library_b_and_reports_it(
    db_session, scan_alias,
):
    db = db_session
    root_a, _root_b, lib_a, _lib_b, target = scan_alias
    _new_song(root_a, 2)

    stats = scan_library.scan_music(db)
    db.flush()

    assert stats.tracks == 1
    local = db.scalars(select(Artist).where(Artist.id != target.id)).all()
    assert len(local) == 1 and local[0].name == "Main" and local[0].mbid is None
    assert _count(db, Track) == 2
    assert _count_tracks_of(db, target.id) == 1, "the target keeps only its own track"
    mf = db.scalar(select(MediaFile).where(MediaFile.path.like("%02 - Song 2.flac")))
    assert mf.library_id == lib_a.id
    notes = [w for w in stats.warnings if "alias" in w]
    assert len(notes) == 1 and "Main" in notes[0] and str(target.id) in notes[0]
    assert "Library B" in notes[0] and "Library A" in notes[0]
    assert stats.warning_kinds[notes[0]] == "alias"

    for _ in range(2):                          # a rerun adds nothing and reports it again
        again = scan_library.scan_music(db)
        db.flush()
        assert again.artists == 0 and again.tracks == 0 and _count(db, Artist) == 2
        assert len([w for w in again.warnings if "alias" in w]) == 1


def test_the_scan_still_files_a_same_library_track_under_the_alias_target(db_session, scan_alias):
    db = db_session
    _root_a, root_b, _lib_a, lib_b, target = scan_alias
    _new_song(root_b, 2)

    stats = scan_library.scan_music(db)
    db.flush()

    assert _count(db, Artist) == 1 and stats.tracks == 1 and stats.artists == 0
    assert not [w for w in stats.warnings if "alias" in w]
    mf = db.scalar(select(MediaFile).where(MediaFile.path.like("%02 - Song 2.flac")))
    assert mf.library_id == lib_b.id


# ---------------------------------------------------------------------------
# 3. Reporting: every deferred or refused item is identifiable
# ---------------------------------------------------------------------------
def test_deferred_items_are_named_in_the_summary_even_after_twenty_other_conflicts(db_session, caplog):
    """GPT's probe: with 20 earlier conflicts the summary used to say '1 record(s) deferred; first 3:' and name none."""
    db = db_session
    _library(db, "Movies", LibraryKind.movies, MA, 0)
    _library(db, "Movies 4K", LibraryKind.movies, MB, 1)
    stats = sync.SyncStats()
    for i in range(20):
        stats.note_conflict(f"Radarr movie {1000 + i} ('Other {i}'): candidates disagree on tmdb_id")
    payload = {"id": 5, "title": "Heat", "year": 1995, "path": r"\\nas\media\NewMovies\Heat (1995)"}
    assert sync._upsert_movie(db, payload, stats) is None

    assert stats.conflicts == 21 and stats.unresolved_library == 1
    assert len(stats.conflict_samples) == 20, "the sample list keeps its cap"
    assert len(stats.conflict_items) == 21 and "Radarr movie 5" in stats.conflict_items[-1]
    with caplog.at_level(logging.WARNING, logger=sync.log.name):
        stats.log_summary()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Radarr movie 5 ('Heat')" in text and r"\\nas\media\NewMovies" in text
    assert text.count("Other ") == 20, "every conflict is listed, not only the deferred one"


def test_every_deferred_record_is_listed_one_per_line_with_no_cut_off(db_session, caplog):
    db = db_session
    _library(db, "Movies", LibraryKind.movies, MA, 0)
    _library(db, "Movies 4K", LibraryKind.movies, MB, 1)
    stats = sync.SyncStats()
    for i in range(45):
        sync._upsert_movie(db, {"id": i + 1, "title": f"Film {i}", "year": 2000,
                                "path": rf"\\nas\media\NewMovies\Film {i} (2000)"}, stats)
    assert stats.unresolved_library == 45 and len(stats.conflict_samples) == 20 and len(stats.deferred_items) == 45

    with caplog.at_level(logging.WARNING, logger=sync.log.name):
        stats.log_summary()
    messages = [r.getMessage() for r in caplog.records]
    header = next(m for m in messages if "45 record(s) deferred" in m)
    assert "one per line" in header or "each is listed" in header
    for i in range(45):
        assert sum(f"Radarr movie {i + 1} ('Film {i}')" in m for m in messages) >= 1, f"Film {i} is not named"


def test_a_refused_alias_is_counted_and_listed_in_the_summary(db_session, alias_into_b, caplog):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    stats = sync.SyncStats()
    sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), stats)
    with caplog.at_level(logging.WARNING, logger=sync.log.name):
        stats.log_summary()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "1 merge alias" in text and "Lidarr artist 31 ('Alias')" in text and str(target.id) in text


def test_the_scan_summary_logs_its_warnings(db_session, caplog):
    stats = scan_library.FolderScanStats()
    stats.warnings.append("artist 'X' (1) has files in 2 libraries (A, B); it stays one row")
    with caplog.at_level(logging.WARNING, logger=scan_library.log.name):
        stats.log_summary("music")
    assert any("artist 'X'" in r.getMessage() for r in caplog.records)


# ===========================================================================
# Follow-ups of 2026-12-14 (Jon's answers of 2026-12-13, and the review of 9d0522b..84797c0)
# ===========================================================================
# ---------------------------------------------------------------------------
# F1. A refused alias in *arr sync makes the library-local row under the alias TARGET's name
# ---------------------------------------------------------------------------
def test_a_refused_alias_in_sync_makes_the_local_row_under_the_targets_name(db_session, alias_into_b):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b
    out = sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), sync.SyncStats())
    db.flush()
    assert out.id != target.id and out.name == "Main" and out.lidarr_id == 31
    again = sync._upsert_artist(db, _alias_payload(UA + r"\Alias"), sync.SyncStats())
    db.flush()
    assert again.id == out.id and again.name == "Main" and _count(db, Artist) == 2


def test_a_refused_alias_in_sync_then_a_scan_of_the_same_library_makes_one_row(db_session, scan_alias):
    db = db_session
    root_a, _root_b, lib_a, _lib_b, target = scan_alias
    stats = sync.SyncStats()
    local = sync._upsert_artist(db, {"id": 31, "artistName": "Alias", "path": str(root_a / "Alias")}, stats)
    db.flush()
    assert local.id != target.id and stats.alias_refused == 1
    _new_song(root_a, 2)

    scanned = scan_library.scan_music(db)
    db.flush()

    assert _count(db, Artist) == 2, "the sync row is found by the scan, no second row is made"
    assert scanned.artists == 0 and scanned.tracks == 1
    assert _count_tracks_of(db, local.id) == 1 and _count_tracks_of(db, target.id) == 1
    assert db.get(Artist, local.id).lidarr_id == 31 and db.get(Artist, local.id).name == "Main"


# ---------------------------------------------------------------------------
# F2. The music-video scan's alias path gets the library check
# ---------------------------------------------------------------------------
@pytest.fixture()
def mv_alias(db_session, tmp_path, system_user, monkeypatch):
    """Two music-video libraries. 'Main' already has a video in B; the alias 'Alias' -> 'Main' was saved by a merge."""
    from app.models.music import MusicVideo, MusicVideoRelease
    from app.services import scan_music_videos

    db = db_session
    root_a, root_b = tmp_path / "mv-a", tmp_path / "mv-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a = _library(db, "Videos A", LibraryKind.music_videos, root_a, 0)
    lib_b = _library(db, "Videos B", LibraryKind.music_videos, root_b, 1)
    target = Artist(name="Main")
    db.add(target)
    db.flush()
    rel = MusicVideoRelease(artist_id=target.id, title="Hits", source_subpath="Hits")
    db.add(rel)
    db.flush()
    mv = MusicVideo(release_id=rel.id, artist_id=target.id, title="Old", source_subpath="01 - Old.mp4", disc_number=1)
    db.add(mv)
    db.flush()
    existing = root_b / "Main" / "Hits" / "01 - Old.mp4"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"\0" * 16)
    _file(db, MediaKind.music_video, mv.id, str(existing), lib_b)
    db.add(ArtistAlias(name_key="alias", source_name="Alias", target_artist_id=target.id))
    db.add(ArtistAlias(name_key="alias two", source_name="Alias Two", target_artist_id=target.id))
    db.flush()
    monkeypatch.setattr(scan_music_videos, "grab_frame", lambda *_a, **_k: None)
    return scan_music_videos, root_a, root_b, lib_a, lib_b, target


def _mv_video(root, artist_folder, name="01 - New.mp4"):
    path = root / artist_folder / "Hits" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 16)
    return path


def _mv_artist_of(db, path_suffix):
    from app.models.music import MusicVideo

    mf = db.scalar(select(MediaFile).where(MediaFile.kind == MediaKind.music_video, MediaFile.path.endswith(path_suffix, autoescape=True)))  # a bare LIKE reads a backslash as its escape on PostgreSQL
    return db.get(Artist, db.get(MusicVideo, mf.ref_id).artist_id)


def test_the_music_video_scan_does_not_file_a_library_a_folder_under_an_alias_target_of_library_b(db_session, mv_alias):
    db = db_session
    scan_mv, root_a, _root_b, _lib_a, _lib_b, target = mv_alias
    _mv_video(root_a, "Alias")

    stats = scan_mv.scan(db)
    db.flush()

    artist = _mv_artist_of(db, r"Alias\Hits\01 - New.mp4".replace("\\", os.sep))
    assert artist.id != target.id and artist.name == "Main", "a row of Library A, made under the target's name"
    assert _count(db, Artist) == 2 and stats.artists_upserted == 1
    assert len(stats.warnings) == 1
    note = stats.warnings[0]
    assert "Alias" in note and "Main" in note and str(target.id) in note and "Videos A" in note and "Videos B" in note

    again = scan_mv.scan(db)                    # a rerun finds the local row and reports it again
    db.flush()
    assert _count(db, Artist) == 2 and again.artists_upserted == 0 and len(again.warnings) == 1


def test_the_music_video_scan_still_files_a_same_library_folder_under_the_alias_target(db_session, mv_alias):
    db = db_session
    scan_mv, _root_a, root_b, _lib_a, _lib_b, target = mv_alias
    _mv_video(root_b, "Alias")

    stats = scan_mv.scan(db)
    db.flush()

    assert _mv_artist_of(db, r"Alias\Hits\01 - New.mp4".replace("\\", os.sep)).id == target.id
    assert _count(db, Artist) == 1 and stats.warnings == []


def test_two_music_video_aliases_to_one_target_are_each_reported(db_session, mv_alias):
    db = db_session
    scan_mv, root_a, _root_b, _lib_a, _lib_b, target = mv_alias
    _mv_video(root_a, "Alias")
    _mv_video(root_a, "Alias Two")

    stats = scan_mv.scan(db)
    db.flush()

    assert len(stats.warnings) == 2
    assert any("'Alias'" in w for w in stats.warnings) and any("'Alias Two'" in w for w in stats.warnings)
    assert _count(db, Artist) == 2, "both folders file under the one row of Library A"


# ---------------------------------------------------------------------------
# F3. A Lidarr artist with files in two music libraries keeps each library's albums with a row of that library
# ---------------------------------------------------------------------------
class _TwoLibLidarr:
    def __init__(self, files, albums, tracks):
        self.files, self.albums, self.tracks = files, albums, tracks

    def list_track_files(self, _id):
        return self.files

    def list_albums(self, _id):
        return self.albums

    def list_tracks(self, album_id):
        return self.tracks.get(album_id, [])


def _track_payload(num, title="Tune"):
    return {"id": num, "title": title, "trackNumber": "1", "mediumNumber": 1, "hasFile": True, "trackFileId": num}


@pytest.fixture()
def two_libs_with_b_album(db_session):
    """Library B already holds 'Old B' with album 'Album B' (mbid mb-album-b) and one file."""
    db = db_session
    lib_a = _library(db, "Library A", LibraryKind.music, UA, 0)
    lib_b = _library(db, "Library B", LibraryKind.music, UB, 1)
    old = Artist(name="Old B")
    db.add(old)
    db.flush()
    album = Album(artist_id=old.id, title="Album B", mbid="mb-album-b")
    db.add(album)
    db.flush()
    track = Track(album_id=album.id, title="Tune B", track_number=1, disc_number=1)
    db.add(track)
    db.flush()
    _file(db, MediaKind.track, track.id, UB + r"\Artist\Album B\Tune B.flac", lib_b)
    return lib_a, lib_b, old, album


def test_an_existing_library_b_album_is_not_pulled_under_the_library_a_artist(db_session, two_libs_with_b_album):
    """GPT's probe: the Library B album was reparented to the Library A artist, which then spanned both libraries."""
    db = db_session
    lib_a, lib_b, old, old_album = two_libs_with_b_album
    path_a, path_b = UA + r"\Artist\Album A\Tune A.flac", UB + r"\Artist\Album B\Tune B.flac"
    lidarr = _TwoLibLidarr(
        [{"id": 101, "path": path_a}, {"id": 102, "path": path_b}],
        [{"id": 201, "title": "Album A", "foreignAlbumId": "mb-album-a"},
         {"id": 202, "title": "Album B", "foreignAlbumId": "mb-album-b"}],
        {201: [_track_payload(101, "Tune A")], 202: [_track_payload(102, "Tune B")]})
    stats = sync.SyncStats()

    artist = sync._sync_one_artist(db, lidarr, {"id": 31, "artistName": "Artist", "path": UA + r"\Artist"}, stats, throttle=False)
    db.flush()

    assert artist is not None and artist.id != old.id
    assert db.get(Album, old_album.id).artist_id == old.id, "the Library B album stays with its Library B artist"
    assert library_scope.artist_libs(db, old.id) == {lib_b.id}
    assert [a.title for a in db.scalars(select(Album).where(Album.artist_id == artist.id))] == ["Album A"]
    assert not library_scope.spans(library_scope.artist_libs(db, artist.id))
    assert all(a.artist_id in (artist.id, old.id) for a in db.scalars(select(Album)).all())
    assert any("Album B" in item and "Library B" in item for item in stats.conflict_items), "the album left in place is reported"
    # Lidarr's album payload has no path: the album folder comes from its track-file path.
    assert any(i["kind"] == "refused" and i["item"] == "album" and
               UB + r"\Artist\Album B" in i["paths"] for i in stats.left_alone)


def test_a_new_library_b_album_of_a_two_library_artist_goes_to_a_row_of_library_b(db_session):
    db = db_session
    lib_a = _library(db, "Library A", LibraryKind.music, UA, 0)
    lib_b = _library(db, "Library B", LibraryKind.music, UB, 1)
    lidarr = _TwoLibLidarr(
        [{"id": 101, "path": UA + r"\Artist\Album A\Tune A.flac"}, {"id": 102, "path": UB + r"\Artist\Album B\Tune B.flac"}],
        [{"id": 201, "title": "Album A"}, {"id": 202, "title": "Album B"}],
        {201: [_track_payload(101, "Tune A")], 202: [_track_payload(102, "Tune B")]})
    stats = sync.SyncStats()

    artist = sync._sync_one_artist(db, lidarr, {"id": 31, "artistName": "Artist", "path": UA + r"\Artist"}, stats, throttle=False)
    db.flush()

    album_a = db.scalar(select(Album).where(Album.title == "Album A"))
    album_b = db.scalar(select(Album).where(Album.title == "Album B"))
    assert album_a.artist_id == artist.id and album_b.artist_id != artist.id
    local = db.get(Artist, album_b.artist_id)
    assert local.name == "Artist" and local.lidarr_id is None
    assert _count(db, Track) == 2 and db.scalar(select(Track).where(Track.album_id == album_b.id)) is not None
    assert any("Album B" in item and "Library B" in item for item in stats.conflict_items)
    assert any(i["item"] == "album" and UB + r"\Artist\Album B" in i["paths"]
               for i in stats.left_alone), "the new album's folder must be shown, not paths=[]"
    # A rerun adds nothing.
    sync._sync_one_artist(db, lidarr, {"id": 31, "artistName": "Artist", "path": UA + r"\Artist"}, sync.SyncStats(), throttle=False)
    db.flush()
    assert _count(db, Artist) == 2 and _count(db, Album) == 2 and _count(db, Track) == 2
    assert lib_a is not None and lib_b is not None


def test_a_track_whose_file_is_in_another_library_than_its_album_is_left_alone_and_reported(db_session):
    db = db_session
    _library(db, "Library A", LibraryKind.music, UA, 0)
    _library(db, "Library B", LibraryKind.music, UB, 1)
    lidarr = _TwoLibLidarr(
        [{"id": 101, "path": UA + r"\Artist\Mixed\Tune A.flac"}, {"id": 102, "path": UB + r"\Artist\Mixed\Tune B.flac"}],
        [{"id": 201, "title": "Mixed"}],
        {201: [_track_payload(101, "Tune A"), {**_track_payload(102, "Tune B"), "trackNumber": "2"}]})
    stats = sync.SyncStats()

    sync._sync_one_artist(db, lidarr, {"id": 31, "artistName": "Artist", "path": UA + r"\Artist"}, stats, throttle=False)
    db.flush()

    assert [t.title for t in db.scalars(select(Track))] == ["Tune A"]
    assert any("Tune B" in item and "Library B" in item for item in stats.conflict_items)
    assert any(i["item"] == "track" and UB + r"\Artist\Mixed\Tune B.flac" in i["paths"]
               for i in stats.left_alone), "the refused track's file path must be shown, not paths=[]"


def test_one_music_library_syncs_albums_and_tracks_as_before(db_session):
    db = db_session
    _library(db, "Music", LibraryKind.music, UA, 0)
    lidarr = _TwoLibLidarr(
        [{"id": 101, "path": UA + r"\Artist\Album A\Tune A.flac"}],
        [{"id": 201, "title": "Album A"}], {201: [_track_payload(101, "Tune A")]})
    stats = sync.SyncStats()
    artist = sync._sync_one_artist(db, lidarr, {"id": 31, "artistName": "Artist", "path": UA + r"\Artist"}, stats, throttle=False)
    db.flush()
    assert _count(db, Artist) == 1 and _count(db, Album) == 1 and _count(db, Track) == 1 and stats.conflicts == 0
    assert db.scalar(select(Album)).artist_id == artist.id


# ---------------------------------------------------------------------------
# F4. The music scan names every refused alias (source, target, library), not one line per target
# ---------------------------------------------------------------------------
def test_two_aliases_to_one_target_are_each_named_in_the_scan_report(db_session, scan_alias, monkeypatch):
    db = db_session
    root_a, _root_b, _lib_a, _lib_b, target = scan_alias
    db.add(ArtistAlias(name_key="alias two", source_name="Alias Two", target_artist_id=target.id))
    db.flush()
    monkeypatch.setattr(scan_library, "read_tags", lambda p: {
        "albumartist": "Alias Two" if "Alias Two" in p else "Alias", "album": "Great Album"})
    _new_song(root_a, 2)
    _new_song(root_a, 3)
    other = root_a / "Alias Two" / "Great Album (2001)" / "04 - Song 4.flac"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"\0" * 16)

    stats = scan_library.scan_music(db)
    db.flush()

    notes = [w for w in stats.warnings if "alias" in w]
    assert len(notes) == 2, notes
    one = next(n for n in notes if "'Alias'" in n)
    two = next(n for n in notes if "'Alias Two'" in n)
    assert "2 file(s)" in one and "1 file(s)" in two, "files of one alias are counted in its line"
    assert "Song 2" in one or "02 - Song 2.flac" in one or "03 - Song 3.flac" in one, "an example file is named"
    assert all("Main" in n and str(target.id) in n and "Library A" in n and "Library B" in n for n in notes)


def test_every_refused_alias_is_logged_past_the_admin_cap(db_session, scan_alias, monkeypatch, caplog):
    db = db_session
    root_a, _root_b, _lib_a, _lib_b, target = scan_alias
    count = scan_library.ALIAS_NOTES_CAP + 5
    for i in range(count):
        db.add(ArtistAlias(name_key=f"alias {i:02d}", source_name=f"Alias {i:02d}", target_artist_id=target.id))
        path = root_a / f"Alias {i:02d}" / "Great Album (2001)" / "01 - Song 1.flac"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\0" * 16)
    db.flush()
    monkeypatch.setattr(scan_library, "read_tags", lambda p: {
        "albumartist": os.path.basename(os.path.dirname(os.path.dirname(p))), "album": "Great Album"})

    with caplog.at_level(logging.WARNING, logger=scan_library.log.name):
        stats = scan_library.scan_music(db)
    db.flush()

    shown = [w for w in stats.warnings if "alias" in w]
    assert len(shown) == scan_library.ALIAS_NOTES_CAP + 1, "Admin gets the cap and one line for the rest"
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for i in range(count):
        assert f"'Alias {i:02d}'" in logged, f"alias {i} is not in the log"


# ---------------------------------------------------------------------------
# F5. The webhook refresh logs its refusals and deferrals
# ---------------------------------------------------------------------------
def test_refresh_artist_logs_what_it_left_alone(db_session, alias_into_b, monkeypatch, caplog):
    db = db_session
    _lib_a, _lib_b, target = alias_into_b

    class _Client(_Lidarr):
        def __init__(self, *_a):
            super().__init__(UA)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get_artist(self, _id):
            return _alias_payload(UA + r"\Alias")

    monkeypatch.setattr(sync.arr_settings, "configured", lambda app: True)
    monkeypatch.setattr(sync.arr_settings, "creds", lambda app: ("http://lidarr.invalid", "key"))
    monkeypatch.setattr(sync, "LidarrClient", _Client)

    with caplog.at_level(logging.WARNING, logger=sync.log.name):
        out = sync.refresh_artist(db, 31)

    assert out is not None and out.id != target.id
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "1 merge alias" in text and "Lidarr artist 31 ('Alias')" in text and str(target.id) in text
