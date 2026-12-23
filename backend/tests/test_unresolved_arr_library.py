"""Jon's decision (2026-12-13, HQ f7-unresolved-arr-library): defer and report unresolved *arr matches.

In an install with two or more libraries of an *arr app's kind, a Radarr, Sonarr or Lidarr record whose library
cannot be identified (no library folder holds its paths, no `arr_library_map` root covers them, or it reports no
path at all) is not matched at all: no details attached, no fold, no new row. It is counted (`conflicts` and
`unresolved_library`) and reported in `conflict_samples` with the *arr item and the path that did not map. The
next sync retries it, and it matches once the mapping is fixed. An install with one library of the kind (or none)
behaves as before. Synthetic rows on the in-memory database; nothing here reads a live library.
"""
from __future__ import annotations

import logging

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Season, Series
from app.services import arr_library_map, library_scope, sync

MA, MB = r"\\nas\media\Movies", r"\\nas\media\Movies4K"
TA, TB = r"\\nas\media\TV", r"\\nas\media\TV4K"
UA, UB = r"\\nas\media\Music", r"\\nas\media\Music2"
LOST_M, LOST_T, LOST_U = r"\\nas\media\NewMovies", r"\\nas\media\NewTV", r"\\nas\media\NewMusic"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key", "tmdb_api_key"):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    monkeypatch.setattr(settings, "art_root", tmp_path / "art")


def _libraries(db, kind, root_a, root_b=None):
    a = Library(name="Library A", kind=kind, sort_order=0)
    db.add(a)
    libs = [a]
    if root_b is not None:
        b = Library(name="Library B", kind=kind, sort_order=1)
        db.add(b)
        libs.append(b)
    db.flush()
    for lib, root in zip(libs, (root_a, root_b)):
        db.add(LibraryFolder(library_id=lib.id, path=root))
    db.flush()
    return libs


def _file(db, kind, ref_id, path, lib):
    f = MediaFile(kind=kind, ref_id=ref_id, path=path, library_id=lib.id, scan_state=ScanState.ready)
    db.add(f)
    db.flush()
    return f


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def _state(db):
    return (
        sorted((str(m.id), m.title, m.radarr_id, m.tmdb_id) for m in db.scalars(select(Movie)).all()),
        sorted((str(s.id), s.title, s.sonarr_id, s.tvdb_id) for s in db.scalars(select(Series)).all()),
        sorted((str(e.id), str(e.series_id), e.season_number, e.episode_number) for e in db.scalars(select(Episode)).all()),
        sorted((str(a.id), a.name, a.lidarr_id, a.mbid) for a in db.scalars(select(Artist)).all()),
        sorted((str(a.id), str(a.artist_id), a.title, a.mbid) for a in db.scalars(select(Album)).all()),
        sorted((str(t.id), str(t.album_id), t.title) for t in db.scalars(select(Track)).all()),
        sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all()),
    )


def _scan_movie(db, lib, root):
    m = Movie(title="Heat", year=1995)
    db.add(m)
    db.flush()
    _file(db, MediaKind.movie, m.id, f"{root}\\Heat (1995)\\Heat.mkv", lib)
    return m


def _scan_series(db, lib, root):
    s = Series(title="Doctor Who")
    db.add(s)
    db.flush()
    db.add(Season(series_id=s.id, season_number=1))
    ep = Episode(series_id=s.id, season_number=1, episode_number=1)
    db.add(ep)
    db.flush()
    _file(db, MediaKind.episode, ep.id, f"{root}\\Doctor Who\\S01E01.mkv", lib)
    return s


def _scan_artist(db, lib, root):
    artist = Artist(name="Blur")
    db.add(artist)
    db.flush()
    album = Album(artist_id=artist.id, title="Parklife")
    db.add(album)
    db.flush()
    t = Track(album_id=album.id, title="Song 1", track_number=1, disc_number=1)
    db.add(t)
    db.flush()
    _file(db, MediaKind.track, t.id, f"{root}\\Blur\\Parklife\\01 Song 1.flac", lib)
    return artist


def _radarr_payload(root):
    return {"id": 5, "title": "Heat", "year": 1995, "tmdbId": 949, "path": f"{root}\\Heat (1995)",
            "rootFolderPath": root}


def _sonarr_payload(root):
    return {"id": 7, "title": "Doctor Who", "tvdbId": 78804, "path": f"{root}\\Doctor Who", "rootFolderPath": root}


def _lidarr_payload(root):
    return {"id": 3, "artistName": "Blur", "foreignArtistId": "mb-blur", "path": f"{root}\\Blur",
            "rootFolderPath": root}


class _Lidarr:
    def __init__(self, root):
        self.files = [{"id": 101, "path": f"{root}\\Blur\\Parklife\\01 Song 1.flac"}]
        self.albums = [{"id": 15, "title": "Parklife", "foreignAlbumId": "mb-album"}]
        self.tracks = [{"id": 201, "title": "Song 1", "trackNumber": "1", "mediumNumber": 1, "hasFile": True,
                        "trackFileId": 101}]

    def list_track_files(self, _id):
        return self.files

    def list_albums(self, _id):
        return self.albums

    def list_tracks(self, _id):
        return self.tracks


class _Sonarr:
    def __init__(self, payloads, root):
        self.payloads = payloads
        self.root = root

    def list_series(self):
        return self.payloads

    def list_episodes(self, _id):
        return [{"id": 900, "seasonNumber": 1, "episodeNumber": 1, "title": "Rose", "hasFile": True, "episodeFileId": 55}]

    def list_episode_files(self, _id):
        return [{"id": 55, "path": f"{self.root}\\Doctor Who\\S01E01.mkv", "size": 1}]


def _assert_reported(stats, what, item_id, title, path):
    assert stats.conflicts == 1 and stats.unresolved_library == 1 and len(stats.conflict_samples) == 1
    sample = stats.conflict_samples[0]
    assert what in sample and str(item_id) in sample and repr(title) in sample, sample
    assert path in sample and "deferred" in sample, sample


# ---------------------------------------------------------------------------
# Radarr
# ---------------------------------------------------------------------------
def test_an_unresolved_radarr_record_is_deferred_reported_and_matches_once_the_mapping_is_fixed(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.movies, MA, MB)
    scan = _scan_movie(db, lib_a, MA)       # the row a title match would have adopted
    before = _state(db)

    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _radarr_payload(LOST_M), stats)
    db.flush()

    assert out is None and _state(db) == before, "nothing attached, no fold, no new row"
    _assert_reported(stats, "Radarr movie", 5, "Heat", LOST_M)
    assert stats.matched_by_name == 0 and stats.pending_movies == []

    for _ in range(2):                      # reruns change nothing and report again
        again = sync.SyncStats()
        assert sync._upsert_movie(db, _radarr_payload(LOST_M), again) is None
        db.flush()
        assert _state(db) == before and again.unresolved_library == 1

    arr_library_map.set_root_library(db, "radarr", LOST_M, lib_a.id)     # the mapping is fixed
    fixed = sync.SyncStats()
    out = sync._upsert_movie(db, _radarr_payload(LOST_M), fixed)
    db.flush()
    assert out is not None and out.id == scan.id and out.radarr_id == 5 and out.tmdb_id == 949
    assert fixed.unresolved_library == 0 and fixed.conflicts == 0 and _count(db, Movie) == 1


def test_an_unresolved_radarr_record_is_not_folded_and_makes_no_new_row_when_nothing_matches(db_session):
    db = db_session
    _libraries(db, LibraryKind.movies, MA, MB)
    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _radarr_payload(LOST_M), stats) is None
    db.flush()
    assert _count(db, Movie) == 0 and stats.movies_upserted == 0 and stats.unresolved_library == 1


def test_a_resolved_radarr_record_in_a_two_library_install_is_unaffected(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.movies, MA, MB)
    scan = _scan_movie(db, lib_a, MA)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _radarr_payload(MA), stats)
    assert out.id == scan.id and stats.unresolved_library == 0 and stats.conflicts == 0


# ---------------------------------------------------------------------------
# Sonarr
# ---------------------------------------------------------------------------
def test_an_unresolved_sonarr_record_is_deferred_reported_and_matches_once_the_mapping_is_fixed(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.tv, TA, TB)
    scan = _scan_series(db, lib_a, TA)
    before = _state(db)

    stats = sync.SyncStats()
    out = sync._upsert_series(db, _sonarr_payload(LOST_T), stats, paths=[f"{LOST_T}\\Doctor Who\\S01E01.mkv"])
    db.flush()

    assert out is None and _state(db) == before
    _assert_reported(stats, "Sonarr series", 7, "Doctor Who", LOST_T)
    assert stats.matched_by_name == 0

    arr_library_map.set_root_library(db, "sonarr", LOST_T, lib_a.id)
    fixed = sync.SyncStats()
    out = sync._upsert_series(db, _sonarr_payload(LOST_T), fixed, paths=[f"{LOST_T}\\Doctor Who\\S01E01.mkv"])
    db.flush()
    assert out is not None and out.id == scan.id and out.sonarr_id == 7
    assert fixed.unresolved_library == 0 and fixed.conflicts == 0 and _count(db, Series) == 1


def test_the_sonarr_pass_attaches_no_seasons_or_episodes_to_a_deferred_series(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.tv, TA, TB)
    _scan_series(db, lib_a, TA)
    before = _state(db)
    stats = sync.SyncStats()

    sync._sync_sonarr(db, _Sonarr([_sonarr_payload(LOST_T)], LOST_T), stats)
    db.flush()

    assert _state(db) == before and _count(db, Season) == 1
    assert stats.series_upserted == 0 and stats.episodes_upserted == 0 and stats.unresolved_library == 1


def test_a_sonarr_record_with_no_path_at_all_is_deferred(db_session):
    db = db_session
    _libraries(db, LibraryKind.tv, TA, TB)
    stats = sync.SyncStats()
    assert sync._upsert_series(db, {"id": 7, "title": "Doctor Who"}, stats, paths=[]) is None
    assert stats.unresolved_library == 1 and "no path reported" in stats.conflict_samples[0]
    assert _count(db, Series) == 0


# ---------------------------------------------------------------------------
# Lidarr
# ---------------------------------------------------------------------------
def test_an_unresolved_lidarr_record_is_deferred_with_its_albums_and_tracks_and_matches_once_fixed(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.music, UA, UB)
    scan = _scan_artist(db, lib_a, UA)
    before = _state(db)

    stats = sync.SyncStats()
    out = sync._sync_one_artist(db, _Lidarr(LOST_U), _lidarr_payload(LOST_U), stats, throttle=False)
    db.flush()

    assert out is None and _state(db) == before, "no artist, album or track made or changed"
    _assert_reported(stats, "Lidarr artist", 3, "Blur", LOST_U)
    assert stats.artists_upserted == 0 and stats.albums_upserted == 0 and stats.tracks_upserted == 0

    for _ in range(2):
        again = sync.SyncStats()
        assert sync._sync_one_artist(db, _Lidarr(LOST_U), _lidarr_payload(LOST_U), again, throttle=False) is None
        db.flush()
        assert _state(db) == before and again.unresolved_library == 1

    arr_library_map.set_root_library(db, "lidarr", LOST_U, lib_a.id)
    fixed = sync.SyncStats()
    out = sync._sync_one_artist(db, _Lidarr(LOST_U), _lidarr_payload(LOST_U), fixed, throttle=False)
    db.flush()
    assert out is not None and out.id == scan.id and out.lidarr_id == 3
    assert fixed.unresolved_library == 0 and fixed.conflicts == 0 and _count(db, Artist) == 1


# ---------------------------------------------------------------------------
# Single-library installs and other kinds: unchanged
# ---------------------------------------------------------------------------
def test_with_one_library_of_the_kind_an_unresolved_record_matches_as_before(db_session):
    db = db_session
    (lib_m,) = _libraries(db, LibraryKind.movies, MA)
    (lib_t,) = _libraries(db, LibraryKind.tv, TA)
    (lib_u,) = _libraries(db, LibraryKind.music, UA)
    movie, series, artist = _scan_movie(db, lib_m, MA), _scan_series(db, lib_t, TA), _scan_artist(db, lib_u, UA)

    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _radarr_payload(LOST_M), stats).id == movie.id
    assert sync._upsert_series(db, _sonarr_payload(LOST_T), stats, paths=[]).id == series.id
    assert sync._sync_one_artist(db, _Lidarr(LOST_U), _lidarr_payload(LOST_U), stats, throttle=False).id == artist.id
    assert stats.unresolved_library == 0 and stats.conflicts == 0 and stats.matched_by_name == 3
    assert (_count(db, Movie), _count(db, Series), _count(db, Artist)) == (1, 1, 1)


def test_with_no_library_rows_at_all_an_unresolved_record_makes_its_row_as_before(db_session):
    db = db_session
    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _radarr_payload(LOST_M), stats) is not None
    assert sync._upsert_series(db, _sonarr_payload(LOST_T), stats, paths=[]) is not None
    assert stats.unresolved_library == 0 and stats.conflicts == 0


def test_only_the_apps_own_kind_counts_two_tv_libraries_do_not_defer_radarr(db_session):
    db = db_session
    _libraries(db, LibraryKind.tv, TA, TB)
    (lib_m,) = _libraries(db, LibraryKind.movies, MA)
    movie = _scan_movie(db, lib_m, MA)
    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _radarr_payload(LOST_M), stats).id == movie.id
    assert stats.unresolved_library == 0


# ---------------------------------------------------------------------------
# The helper and the log line
# ---------------------------------------------------------------------------
def test_resolve_record_library_names_the_paths_that_did_not_map(db_session):
    db = db_session
    lib_a, _lib_b = _libraries(db, LibraryKind.movies, MA, MB)
    assert library_scope.resolve_record_library(db, "radarr", [f"{MA}\\Heat\\h.mkv"]) == (lib_a.id, None)
    library, why = library_scope.resolve_record_library(
        db, "radarr", [f"{LOST_M}\\Heat\\h.mkv", None, f"{LOST_M}\\Heat", LOST_M, LOST_M])
    assert library is None and why.startswith("deferred")
    assert f"{LOST_M}\\Heat\\h.mkv" in why and LOST_M in why and "Radarr" in why and "retries" in why
    assert library_scope.resolve_record_library(db, "radarr", [])[1].count("no path reported") == 1


def test_the_sync_summary_logs_how_many_records_were_deferred_and_which(db_session, caplog):
    db = db_session
    _libraries(db, LibraryKind.movies, MA, MB)
    stats = sync.SyncStats()
    sync._upsert_movie(db, _radarr_payload(LOST_M), stats)
    with caplog.at_level(logging.WARNING, logger=sync.log.name):
        stats.log_summary()
    line = next(r.getMessage() for r in caplog.records if "deferred" in r.getMessage())
    assert "1 record(s)" in line and "Radarr movie 5" in line and LOST_M in line
