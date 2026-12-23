"""The *arr details stage and every fold keep libraries apart (spec v1 6.1, v2 3.1, v9 criteria 3, 4, 8).

A Radarr, Sonarr or Lidarr record only meets rows of its own library: a file at a reported path counts when it
is in that library, an external id counts when the row is present there or owns no file, a title-only match
counts when the row has no file elsewhere, and no fold merges rows whose files sit in two libraries. Synthetic
rows on the in-memory database; nothing here reads a live library.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Season, Series
from app.services import fold, library_scope, movie_versions, sync

CrossLibraryFold = getattr(fold, "CrossLibraryFold", fold.FoldError)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "path_rewrite_rules", "")


def _two_libraries(db, kind, root_a, root_b):
    a = Library(name="A", kind=kind, sort_order=0)
    b = Library(name="B", kind=kind, sort_order=1)
    db.add_all([a, b])
    db.flush()
    db.add_all([LibraryFolder(library_id=a.id, path=root_a), LibraryFolder(library_id=b.id, path=root_b)])
    db.flush()
    return a, b


def _file(db, kind, ref_id, path, lib):
    f = MediaFile(kind=kind, ref_id=ref_id, path=path, library_id=lib.id if lib is not None else None,
                  scan_state=ScanState.ready)
    db.add(f)
    db.flush()
    return f


def _snapshot(db):
    return sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all())


# ---------------------------------------------------------------------------
# Movies
# ---------------------------------------------------------------------------
MA, MB = r"\\nas\media\Movies", r"\\nas\media\Movies4K"


def _movie(db, title, year, lib, name, root, **ids):
    m = Movie(title=title, year=year, **ids)
    db.add(m)
    db.flush()
    f = _file(db, MediaKind.movie, m.id, f"{root}\\{name}", lib) if lib is not None else None
    return m, f


def _movie_payload(rid, title, year, root, name=None, *, tmdb=None):
    p = {"id": rid, "title": title, "year": year, "tmdbId": tmdb, "path": f"{root}\\{title} ({year})"}
    if name:
        p["movieFile"] = {"path": f"{root}\\{name}", "size": 1}
    return p


def test_a_tmdb_row_whose_files_are_all_in_another_library_is_not_folded_into_this_librarys_row(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    row_a, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    row_b, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, tmdb_id=949)
    before = _snapshot(db)
    stats = sync.SyncStats()

    out = sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA, "Heat\\Heat.mkv", tmdb=949), stats)
    db.flush()

    assert out.id == row_a.id and out.radarr_id == 5
    assert out.tmdb_id is None, "949 belongs to the other library's entry (unique), so this row does not take it"
    assert db.get(Movie, row_b.id).tmdb_id == 949 and db.get(Movie, row_b.id).radarr_id is None
    assert db.scalar(select(func.count()).select_from(Movie)) == 2
    assert stats.folded == 0 and stats.conflicts == 0
    assert _snapshot(db) == before


def test_a_new_row_does_not_take_a_unique_id_another_librarys_row_holds(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    row_b, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, tmdb_id=949, imdb_id="tt0113277")
    stats = sync.SyncStats()
    payload = _movie_payload(5, "Heat", 1995, MA, None, tmdb=949)
    payload["imdbId"] = "tt0113277"

    out = sync._upsert_movie(db, payload, stats)
    db.flush()

    assert out.id != row_b.id and out.radarr_id == 5 and out.tmdb_id is None and out.imdb_id is None
    assert db.scalar(select(func.count()).select_from(Movie)) == 2


def test_the_title_fallback_skips_a_row_whose_files_are_in_another_library(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    row_b, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB)
    stats = sync.SyncStats()

    out = sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA), stats)
    db.flush()

    assert out.id != row_b.id and out.radarr_id == 5
    assert db.get(Movie, row_b.id).radarr_id is None
    assert stats.matched_by_name == 0 and stats.ambiguous == 0


def test_the_title_fallback_adopts_one_row_of_this_library_and_one_file_less_row(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    row_a, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB)
    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA), stats).id == row_a.id
    assert stats.matched_by_name == 1 and stats.ambiguous == 0

    bare = Movie(title="Alien", year=1979)          # no file at all: eligible in any library
    db.add(bare)
    db.flush()
    s2 = sync.SyncStats()
    assert sync._upsert_movie(db, _movie_payload(6, "Alien", 1979, MB), s2).id == bare.id
    assert s2.matched_by_name == 1


def test_two_title_matches_one_of_them_in_another_library_still_adopt_the_unique_eligible_one(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    row_a, _ = _movie(db, "Heat", 1995, a, "one\\Heat.mkv", MA)
    _movie(db, "Heat", 1995, b, "two\\Heat.mkv", MB)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA), stats)
    assert out.id == row_a.id and stats.ambiguous == 0 and stats.matched_by_name == 1


def test_a_row_carrying_the_radarr_id_in_one_library_and_a_path_owner_in_another_are_refused_not_folded(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    owner, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    before = _snapshot(db)
    stats = sync.SyncStats()

    out = sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA, "Heat\\Heat.mkv"), stats)
    db.flush()

    assert out is None and stats.conflicts == 1 and "librar" in stats.conflict_samples[0]
    assert db.scalar(select(func.count()).select_from(Movie)) == 2 and _snapshot(db) == before


def test_a_file_less_radarr_row_and_the_path_owner_in_its_own_library_still_become_one_row(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    owner, f = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB)
    stats = sync.SyncStats()

    sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA, "Heat\\Heat.mkv"), stats)
    db.flush()

    rows = db.scalars(select(Movie).where(Movie.radarr_id == 5)).all()
    assert len(rows) == 1 and db.get(MediaFile, f.id).ref_id == rows[0].id
    assert db.scalar(select(func.count()).select_from(Movie)) == 2 and stats.folded == 1


def test_a_path_owner_stamped_with_another_library_is_not_a_candidate(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    stray, f = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MA)       # path under A's folder, stamped B
    stats = sync.SyncStats()
    sync._upsert_movie(db, _movie_payload(5, "Heat", 1995, MA, "Heat\\Heat.mkv"), stats)
    db.flush()
    assert db.scalar(select(func.count()).select_from(Movie)) == 2 and stats.folded == 0
    assert db.get(MediaFile, f.id).ref_id == stray.id


def test_the_movie_fold_refuses_rows_whose_files_sit_in_two_libraries_and_changes_nothing(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    one, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    two, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB)
    before = _snapshot(db)
    with pytest.raises(CrossLibraryFold):
        movie_versions._fold(db, one, two)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Movie)) == 2 and _snapshot(db) == before


def test_merge_twins_leaves_a_pair_with_files_in_two_libraries_alone(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    one, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA)
    _file(db, MediaKind.movie, one.id, f"{MB}\\Heat\\Heat.mkv", b)    # the first row also holds a file in B
    two, _ = _movie(db, "Heat", 1995, a, "other\\Heat.mkv", MA)       # oldest file of both is in A
    # `two` is a same-library twin of `one` by file, but `one` spans A and B: not a safe fold
    assert movie_versions.merge_twins(db) == 0
    assert db.scalar(select(func.count()).select_from(Movie)) == 2


# ---------------------------------------------------------------------------
# Series
# ---------------------------------------------------------------------------
TA, TB = r"\\nas\media\TV", r"\\nas\media\TV4K"


def _series(db, title, lib, root, eps=((1, 1),), **ids):
    s = Series(title=title, **ids)
    db.add(s)
    db.flush()
    files = {}
    for sn, en in eps:
        if db.scalar(select(Season).where(Season.series_id == s.id, Season.season_number == sn)) is None:
            db.add(Season(series_id=s.id, season_number=sn))
        e = Episode(series_id=s.id, season_number=sn, episode_number=en)
        db.add(e)
        db.flush()
        if lib is not None:
            files[(sn, en)] = _file(db, MediaKind.episode, e.id, f"{root}\\{title}\\S{sn:02d}E{en:02d}.mkv", lib)
    return s, files


def _paths(root, show, eps=((1, 1),)):
    return [f"{root}\\{show}\\S{sn:02d}E{en:02d}.mkv" for sn, en in eps]


def test_a_tvdb_row_whose_episodes_are_all_in_another_library_is_not_folded_into_this_librarys_series(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    sa, _ = _series(db, "Fargo", a, TA)
    sb, _ = _series(db, "Fargo", b, TB, tvdb_id=269613)
    before = _snapshot(db)
    stats = sync.SyncStats()

    out = sync._upsert_series(db, {"id": 5, "title": "Fargo", "tvdbId": 269613, "path": f"{TA}\\Fargo"}, stats,
                              paths=_paths(TA, "Fargo"))
    db.flush()

    assert out.id == sa.id and out.sonarr_id == 5 and out.tvdb_id is None
    assert db.get(Series, sb.id).tvdb_id == 269613 and db.get(Series, sb.id).sonarr_id is None
    assert db.scalar(select(func.count()).select_from(Series)) == 2 and stats.folded == 0 and stats.conflicts == 0
    assert _snapshot(db) == before


def test_sonarr_matches_by_the_path_owner_first_and_folds_its_file_less_row_in_the_same_library(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    arr_row = Series(title="Fargo", sonarr_id=5)
    db.add(arr_row)
    sa, files = _series(db, "Fargo", a, TA)
    _series(db, "Fargo", b, TB, tvdb_id=269613)
    stats = sync.SyncStats()
    out = sync._upsert_series(db, {"id": 5, "title": "Fargo", "tvdbId": 269613, "path": f"{TA}\\Fargo"}, stats,
                              paths=_paths(TA, "Fargo"))
    db.flush()
    assert db.scalar(select(func.count()).select_from(Series)) == 2 and stats.folded == 1
    assert db.get(MediaFile, files[(1, 1)].id).ref_id in {e.id for e in db.scalars(select(Episode).where(Episode.series_id == out.id))}
    assert out.sonarr_id == 5


def test_the_series_title_fallback_skips_a_series_with_episodes_in_another_library(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    sb, _ = _series(db, "Fargo", b, TB)
    stats = sync.SyncStats()
    out = sync._upsert_series(db, {"id": 5, "title": "Fargo", "path": f"{TA}\\Fargo"}, stats, paths=[])
    db.flush()
    assert out.id != sb.id and db.get(Series, sb.id).sonarr_id is None and stats.matched_by_name == 0


def test_the_series_title_fallback_adopts_the_unique_eligible_series(db_session):
    # The scan series' files sit in a folder other than the one Sonarr reports, so the series-folder match
    # (test_arr_match_known_library) does not apply and the title decides.
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    sa, _ = _series(db, "Fargo", a, TA)
    _series(db, "Fargo", b, TB)
    for f in db.scalars(select(MediaFile).where(MediaFile.library_id == a.id)).all():
        f.path = f.path.replace("\\Fargo\\", "\\Fargo (scan)\\")
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_series(db, {"id": 5, "title": "Fargo", "path": f"{TA}\\Fargo"}, stats, paths=[])
    assert out.id == sa.id and stats.matched_by_name == 1 and stats.ambiguous == 0


def test_the_series_fold_refuses_rows_with_episodes_in_two_libraries(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    sa, _ = _series(db, "Fargo", a, TA)
    sb, _ = _series(db, "Fargo", b, TB)
    before = _snapshot(db)
    with pytest.raises(CrossLibraryFold):
        fold.fold_series(db, sa, sb)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Series)) == 2 and _snapshot(db) == before


def test_an_episode_never_takes_a_tvdb_id_another_episode_holds(db_session):
    db = db_session
    s, _ = _series(db, "Fargo", None, TA, eps=())
    other = Episode(series_id=s.id, season_number=1, episode_number=9, tvdb_id=777)
    db.add(other)
    db.flush()
    ep = sync._upsert_episode(db, s, {"seasonNumber": 1, "episodeNumber": 1, "title": "x", "tvdbId": 777}, {}, sync.SyncStats())
    db.flush()
    assert ep.tvdb_id is None and db.get(Episode, other.id).tvdb_id == 777


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------
UA, UB = r"\\nas\media\Music", r"\\nas\media\Music2"


def _music(db, artist, album, lib, root, tracks=((1, "One"),), **ids):
    ar = Artist(name=artist, **ids)
    db.add(ar)
    db.flush()
    al = Album(artist_id=ar.id, title=album)
    db.add(al)
    db.flush()
    files = {}
    for n, title in tracks:
        t = Track(album_id=al.id, title=title, track_number=n, disc_number=1)
        db.add(t)
        db.flush()
        if lib is not None:
            files[n] = (t, _file(db, MediaKind.track, t.id, f"{root}\\{artist}\\{album}\\{n:02d} {title}.flac", lib))
        else:
            files[n] = (t, None)
    return ar, al, files


def _mpath(root, artist, album, n, title):
    return f"{root}\\{artist}\\{album}\\{n:02d} {title}.flac"


def test_an_mbid_artist_whose_files_are_all_in_another_library_is_not_folded_into_this_librarys_artist(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, _, fa = _music(db, "Blur", "Parklife", a, UA)
    ar_b, _, _ = _music(db, "Blur", "Parklife", b, UB, mbid="mb-blur")
    before = _snapshot(db)
    stats = sync.SyncStats()

    out = sync._upsert_artist(db, {"id": 3, "artistName": "Blur", "foreignArtistId": "mb-blur", "path": f"{UA}\\Blur"},
                              stats, paths=[_mpath(UA, "Blur", "Parklife", 1, "One")])
    db.flush()

    assert out.id == ar_a.id and out.lidarr_id == 3 and out.mbid is None
    assert db.get(Artist, ar_b.id).mbid == "mb-blur" and db.get(Artist, ar_b.id).lidarr_id is None
    assert db.scalar(select(func.count()).select_from(Artist)) == 2 and stats.folded == 0 and stats.conflicts == 0
    assert _snapshot(db) == before


def test_the_artist_title_fallback_skips_an_artist_with_files_in_another_library(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_b, _, _ = _music(db, "Blur", "Parklife", b, UB)
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 3, "artistName": "Blur", "path": f"{UA}\\Blur"}, stats, paths=[])
    db.flush()
    assert out.id != ar_b.id and stats.matched_by_name == 0 and db.get(Artist, ar_b.id).lidarr_id is None


def test_the_artist_title_fallback_adopts_the_unique_eligible_artist_and_a_file_less_one(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, _, _ = _music(db, "Blur", "Parklife", a, UA)
    _music(db, "Blur", "Leisure", b, UB)
    stats = sync.SyncStats()
    assert sync._upsert_artist(db, {"id": 3, "artistName": "Blur", "path": f"{UA}\\Blur"}, stats, paths=[]).id == ar_a.id
    assert stats.matched_by_name == 1 and stats.ambiguous == 0
    bare = Artist(name="Suede")
    db.add(bare)
    db.flush()
    s2 = sync.SyncStats()
    assert sync._upsert_artist(db, {"id": 4, "artistName": "Suede", "path": f"{UB}\\Suede"}, s2, paths=[]).id == bare.id


def test_an_album_found_by_mbid_in_another_library_is_not_folded(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, al_a, _ = _music(db, "Blur", "Parklife", a, UA)
    ar_b, al_b, _ = _music(db, "Blur", "Parklife", b, UB)
    al_b.mbid = "mb-parklife"
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_album(db, ar_a, {"id": 1, "title": "Parklife", "foreignAlbumId": "mb-parklife"}, stats,
                             paths=[_mpath(UA, "Blur", "Parklife", 1, "One")])
    db.flush()
    assert out.id == al_a.id and out.mbid is None and db.get(Album, al_b.id).mbid == "mb-parklife"
    assert db.scalar(select(func.count()).select_from(Album)) == 2 and stats.folded == 0


def test_a_track_found_by_mbid_in_another_library_is_not_folded_and_does_not_take_its_mbid(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, al_a, fa = _music(db, "Blur", "Parklife", a, UA)
    ar_b, al_b, fb = _music(db, "Blur", "Parklife", b, UB)
    fb[1][0].mbid = "mb-t"
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_track(
        db, al_a, {"id": 1, "title": "One", "trackNumber": "1", "mediumNumber": 1, "foreignTrackId": "mb-t",
                   "hasFile": True, "trackFileId": 9},
        {9: {"id": 9, "path": _mpath(UA, "Blur", "Parklife", 1, "One")}}, stats)
    db.flush()
    assert out.id == fa[1][0].id and out.mbid is None and db.get(Track, fb[1][0].id).mbid == "mb-t"
    assert db.scalar(select(func.count()).select_from(Track)) == 2 and stats.folded == 0


@pytest.mark.parametrize("which", ["artist", "album", "track"])
def test_the_music_folds_refuse_rows_with_files_in_two_libraries(db_session, which):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, al_a, fa = _music(db, "Blur", "Parklife", a, UA)
    ar_b, al_b, fb = _music(db, "Blur", "Parklife", b, UB)
    before = _snapshot(db)
    pair = {"artist": (fold.fold_artist, ar_a, ar_b), "album": (fold.fold_album, al_a, al_b),
            "track": (fold.fold_track, fa[1][0], fb[1][0])}[which]
    with pytest.raises(CrossLibraryFold):
        pair[0](db, pair[1], pair[2])
    db.expire_all()
    assert _snapshot(db) == before
    assert tuple(db.scalar(select(func.count()).select_from(t)) for t in (Artist, Album, Track)) == (2, 2, 2)


def test_a_lidarr_fold_set_across_two_libraries_is_refused_and_counted(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    holder, _, _ = _music(db, "Blur", "Parklife", b, UB, lidarr_id=3)
    owner, _, fa = _music(db, "Blur ", "Parklife", a, UA)
    before = _snapshot(db)
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 3, "artistName": "Blur", "path": f"{UA}\\Blur"}, stats,
                              paths=[_mpath(UA, "Blur ", "Parklife", 1, "One")])
    db.flush()
    assert out is None and stats.conflicts == 1 and "librar" in stats.conflict_samples[0] and stats.folded == 0
    assert db.scalar(select(func.count()).select_from(Artist)) == 2 and _snapshot(db) == before


def test_library_scope_helpers_are_unconstrained_without_a_known_library():
    import uuid
    lib = uuid.uuid4()
    assert library_scope.present_in({lib}, None) and library_scope.only_in({lib, uuid.uuid4()}, None)
    assert library_scope.present_in(set(), lib) and library_scope.only_in(set(), lib)
    assert not library_scope.present_in({uuid.uuid4()}, lib) and not library_scope.only_in({lib, uuid.uuid4()}, lib)
    assert library_scope.present_in({lib, uuid.uuid4()}, lib)


# ---------------------------------------------------------------------------
# Lidarr numbering of file-backed tracks
# ---------------------------------------------------------------------------
def _track_payload(n, title, *, mbid=None, file_id=None, disc=1):
    p = {"id": 100 + n, "title": title, "trackNumber": str(n), "mediumNumber": disc, "foreignTrackId": mbid}
    if file_id is not None:
        p.update(hasFile=True, trackFileId=file_id)
    return p


def test_lidarr_never_renumbers_a_track_that_owns_a_file_and_never_collides_with_a_taken_slot(db_session):
    db = db_session
    ar, al, files = _music(db, "Blur", "Parklife", None, UA, tracks=((1, "Girls"), (2, "Tracy")))
    t1, t2 = files[1][0], files[2][0]
    f1 = _file(db, MediaKind.track, t1.id, _mpath(UA, "Blur", "Parklife", 1, "Girls"), None)
    _file(db, MediaKind.track, t2.id, _mpath(UA, "Blur", "Parklife", 2, "Tracy"), None)
    t1.mbid = "mb-girls"
    db.flush()
    stats = sync.SyncStats()

    out = sync._upsert_track(db, al, _track_payload(2, "Girls & Boys", mbid="mb-girls", file_id=9),
                             {9: {"id": 9, "path": f1.path}}, stats)
    db.flush()

    assert out.id == t1.id
    assert (db.get(Track, t1.id).track_number, db.get(Track, t2.id).track_number) == (1, 2), "disk numbering stays"
    assert db.get(Track, t1.id).title == "Girls & Boys"
    assert db.scalar(select(func.count()).select_from(Track)) == 2 and stats.folded == 0


def test_a_numbering_slot_never_joins_two_file_backed_tracks_that_lidarr_identifies_apart(db_session):
    db = db_session
    ar, al, files = _music(db, "Blur", "Parklife", None, UA, tracks=((1, "Girls"), (3, "Parklife")))
    t1, t3 = files[1][0], files[3][0]
    f1 = _file(db, MediaKind.track, t1.id, _mpath(UA, "Blur", "Parklife", 1, "Girls"), None)
    _file(db, MediaKind.track, t3.id, _mpath(UA, "Blur", "Parklife", 3, "Parklife"), None)
    db.flush()
    stats = sync.SyncStats()

    # Lidarr says the file of track 1 is its track number 3: the file's owner is the identity, the slot is not.
    out = sync._upsert_track(db, al, _track_payload(3, "Girls & Boys", file_id=9), {9: {"id": 9, "path": f1.path}}, stats)
    db.flush()

    assert out.id == t1.id and stats.folded == 0
    assert db.scalar(select(func.count()).select_from(Track)) == 2
    assert (db.get(Track, t1.id).track_number, db.get(Track, t3.id).track_number) == (1, 3)
    assert db.scalar(select(func.count()).select_from(MediaFile)) == 2


def test_a_file_less_track_may_take_lidarrs_number_when_the_slot_is_free_and_not_when_it_is_taken(db_session):
    db = db_session
    ar, al, files = _music(db, "Blur", "Parklife", None, UA, tracks=((1, "Girls"), (5, "Badhead")))
    bare = Track(album_id=al.id, title="x", track_number=9, disc_number=1, mbid="mb-bare")
    db.add(bare)
    db.flush()
    stats = sync.SyncStats()
    sync._upsert_track(db, al, _track_payload(4, "Bank Holiday", mbid="mb-bare"), {}, stats)
    db.flush()
    assert db.get(Track, bare.id).track_number == 4
    sync._upsert_track(db, al, _track_payload(5, "Badhead", mbid="mb-bare"), {}, stats)   # slot 5 is taken
    db.flush()
    assert db.get(Track, bare.id).track_number == 4 and db.get(Track, files[5][0].id).track_number == 5


def test_a_slot_match_still_adopts_when_nothing_else_identifies_the_track(db_session):
    db = db_session
    ar, al, files = _music(db, "Blur", "Parklife", None, UA, tracks=((1, "Girls"),))
    stats = sync.SyncStats()
    out = sync._upsert_track(db, al, _track_payload(1, "Girls & Boys"), {}, stats)
    assert out.id == files[1][0].id and db.scalar(select(func.count()).select_from(Track)) == 1


# ---------------------------------------------------------------------------
# Later passes and reruns (criterion 8): nothing changes, nothing folds across libraries
# ---------------------------------------------------------------------------
def test_a_rerun_of_the_movie_details_pass_with_two_libraries_changes_nothing(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    _movie(db, "Heat", 1995, a, "Heat\Heat.mkv", MA)
    row_b, _ = _movie(db, "Heat", 1995, b, "Heat\Heat.mkv", MB, tmdb_id=949)
    payload = _movie_payload(5, "Heat", 1995, MA, "Heat\Heat.mkv", tmdb=949)
    sync._upsert_movie(db, payload, sync.SyncStats())
    db.flush()
    snap = (_snapshot(db), sorted(((m.title, m.radarr_id, m.tmdb_id) for m in db.scalars(select(Movie)).all()), key=repr))
    for _ in range(2):
        stats = sync.SyncStats()
        sync._upsert_movie(db, payload, stats)
        db.flush()
        assert (_snapshot(db), sorted(((m.title, m.radarr_id, m.tmdb_id) for m in db.scalars(select(Movie)).all()), key=repr)) == snap
        assert stats.folded == 0 and stats.conflicts == 0 and stats.ambiguous == 0
    assert snap[1] == [("Heat", 5, None), ("Heat", None, 949)] and db.get(Movie, row_b.id).radarr_id is None


class _Lidarr:
    def __init__(self, root, artist, album, tracks):
        self.files = [{"id": 100 + n, "path": _mpath(root, artist, album, n, t)} for n, t in tracks]
        self.albums = [{"id": 15, "title": album, "foreignAlbumId": "mb-album"}]
        self.tracks = [{"id": 200 + n, "title": t, "trackNumber": str(n), "mediumNumber": 1, "hasFile": True,
                        "trackFileId": 100 + n} for n, t in tracks]

    def list_track_files(self, _id):
        return self.files

    def list_albums(self, _id):
        return self.albums

    def list_tracks(self, _id):
        return self.tracks


def test_the_whole_lidarr_artist_tree_stays_inside_its_library_on_the_first_pass_and_on_reruns(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, al_a, fa = _music(db, "Blur", "Parklife", a, UA, tracks=((1, "Girls"),))
    ar_b, al_b, fb = _music(db, "Blur", "Parklife", b, UB, tracks=((1, "Girls"),), mbid="mb-blur")
    al_b.mbid = "mb-album"
    fb[1][0].mbid = "mb-girls"
    db.flush()
    lc = _Lidarr(UA, "Blur", "Parklife", [(1, "Girls")])
    lc.tracks[0]["foreignTrackId"] = "mb-girls"
    payload = {"id": 3, "artistName": "Blur", "foreignArtistId": "mb-blur", "path": f"{UA}\Blur"}

    def state():
        return (_snapshot(db), sorted(((x.name, x.lidarr_id, x.mbid) for x in db.scalars(select(Artist)).all()), key=repr),
                sorted(((x.title, x.mbid) for x in db.scalars(select(Album)).all()), key=repr),
                sorted(((x.title, x.mbid, x.track_number) for x in db.scalars(select(Track)).all()), key=repr))

    out = sync._sync_one_artist(db, lc, payload, sync.SyncStats(), throttle=False)
    db.flush()
    assert out.id == ar_a.id
    first = state()
    assert first[1] == [("Blur", 3, None), ("Blur", None, "mb-blur")]
    assert first[2] == [("Parklife", "mb-album"), ("Parklife", None)]
    assert db.get(Track, fb[1][0].id).mbid == "mb-girls" and db.get(Track, fa[1][0].id).mbid is None
    for _ in range(2):
        stats = sync.SyncStats()
        sync._sync_one_artist(db, lc, payload, stats, throttle=False)
        db.flush()
        assert state() == first
        assert stats.folded == 0 and stats.conflicts == 0


def test_the_artist_fold_itself_refuses_when_no_album_pair_would_fold(db_session):
    """Different album titles: nothing folds below the artist, so only the artist-level check can stop the merge."""
    db = db_session
    a, b = _two_libraries(db, LibraryKind.music, UA, UB)
    ar_a, _, _ = _music(db, "Blur", "Parklife", a, UA)
    ar_b, _, _ = _music(db, "Blur", "Leisure", b, UB)
    before = _snapshot(db)
    with pytest.raises(CrossLibraryFold):
        fold.fold_artist(db, ar_a, ar_b)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Artist)) == 2 and _snapshot(db) == before
    assert {al.artist_id for al in db.scalars(select(Album)).all()} == {ar_a.id, ar_b.id}


def test_a_file_backed_track_keeps_its_disk_number_even_when_lidarrs_number_is_free(db_session):
    db = db_session
    ar, al, files = _music(db, "Blur", "Parklife", None, UA, tracks=((1, "Girls"),))
    t1 = files[1][0]
    f1 = _file(db, MediaKind.track, t1.id, _mpath(UA, "Blur", "Parklife", 1, "Girls"), None)
    sync._upsert_track(db, al, _track_payload(7, "Girls & Boys", file_id=9), {9: {"id": 9, "path": f1.path}}, sync.SyncStats())
    db.flush()
    assert (db.get(Track, t1.id).track_number, db.get(Track, t1.id).title) == (1, "Girls & Boys")
