"""Known-library matching corrections (spec v9 criteria 3 and 4, delta on test_arr_match_library_boundary).

1. A Radarr-id candidate meets the same library scope as every other candidate, also when no scan row owns a
   file at a reported path: a row that holds the id but whose files are all in another library is refused and
   counted, never adopted.
2. When Sonarr reports no episode-file paths, the series folder it reports decides: the one series whose episode
   files sit under that folder, in the record's known library, is the candidate. Several owners, an unresolved
   library, files stamped with another library or none, and non-episode files never decide.

Synthetic rows on the in-memory database; nothing here reads a live library.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.tv import Episode, Season, Series
from app.services import sync

MA, MB = r"\\nas\media\Movies", r"\\nas\media\Movies4K"
TA, TB = r"\\nas\media\TV", r"\\nas\media\TV4K"
ELSEWHERE = r"\\nas\media\Unlisted"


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
    files = sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all())
    movies = sorted((str(m.id), m.radarr_id, m.tmdb_id) for m in db.scalars(select(Movie)).all())
    series = sorted((str(s.id), s.sonarr_id, s.tvdb_id) for s in db.scalars(select(Series)).all())
    return files, movies, series


# ---------------------------------------------------------------------------
# Radarr id candidates
# ---------------------------------------------------------------------------
def _movie(db, title, year, lib, name, root, **ids):
    m = Movie(title=title, year=year, **ids)
    db.add(m)
    db.flush()
    f = _file(db, MediaKind.movie, m.id, f"{root}\\{name}", lib) if lib is not None else None
    return m, f


def _payload(rid, title, year, root, name=None):
    p = {"id": rid, "title": title, "year": year, "path": f"{root}\\{title} ({year})"}
    if name:
        p["movieFile"] = {"path": f"{root}\\{name}", "size": 1}
    return p


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_a_radarr_id_row_whose_files_are_all_in_another_library_is_refused_when_no_path_owner_exists(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    before = _snapshot(db)
    stats = sync.SyncStats()

    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, MA), stats)      # Radarr says library A, no file path
    db.flush()

    assert out is None
    assert stats.conflicts == 1 and "librar" in stats.conflict_samples[0]
    assert _count(db, Movie) == 1 and _snapshot(db) == before and db.get(Movie, holder.id).radarr_id == 5


def test_the_refusal_is_the_same_on_every_rerun(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    before = _snapshot(db)
    for n in (1, 2, 3):
        stats = sync.SyncStats()
        assert sync._upsert_movie(db, _payload(5, "Heat", 1995, MA), stats) is None
        db.flush()
        assert stats.conflicts == 1, f"pass {n}"
        assert _snapshot(db) == before and _count(db, Movie) == 1


def test_a_radarr_id_row_in_the_records_own_library_is_still_adopted_without_a_path_owner(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA, radarr_id=5)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, MA), stats)
    assert out.id == holder.id and stats.conflicts == 0 and _count(db, Movie) == 1


def test_a_file_less_radarr_id_row_is_still_adopted_in_any_library(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    bare = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(bare)
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, MB), stats)
    assert out.id == bare.id and stats.conflicts == 0 and _count(db, Movie) == 1


def test_a_radarr_id_row_with_a_file_in_the_records_library_among_others_is_still_adopted(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    _file(db, MediaKind.movie, holder.id, f"{MA}\\Heat\\Heat.mkv", a)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, MA), stats)
    assert out.id == holder.id and stats.conflicts == 0


def test_an_unresolved_radarr_library_is_deferred_not_adopted_by_id(db_session):
    # Jon 2026-12-13: with several libraries, a record whose library is unknown is not matched at all.
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    before = _snapshot(db)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, ELSEWHERE), stats)   # path in no library folder
    assert out is None and stats.unresolved_library == 1 and stats.conflicts == 1
    assert ELSEWHERE in stats.conflict_samples[0] and "Heat" in stats.conflict_samples[0]
    assert _count(db, Movie) == 1 and _snapshot(db) == before


def test_a_record_with_no_paths_at_all_is_deferred_with_several_libraries(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    _movie(db, "Heat", 1995, b, "Heat\\Heat.mkv", MB, radarr_id=5)
    before = _snapshot(db)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, {"id": 5, "title": "Heat", "year": 1995}, stats)
    assert out is None and stats.unresolved_library == 1 and "no path reported" in stats.conflict_samples[0]
    assert _snapshot(db) == before


def test_a_radarr_id_row_in_the_records_library_is_adopted_with_its_path_owner_as_before(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.movies, MA, MB)
    holder, _ = _movie(db, "Heat", 1995, a, "Heat\\Heat.mkv", MA, radarr_id=5)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, MA, "Heat\\Heat.mkv"), stats)
    assert out.id == holder.id and stats.conflicts == 0 and stats.folded == 0


# ---------------------------------------------------------------------------
# Sonarr series folder
# ---------------------------------------------------------------------------
def _series(db, title, lib, root, folder=None, eps=((1, 1),), **ids):
    s = Series(title=title, **ids)
    db.add(s)
    db.flush()
    folder = folder or title
    files = []
    for sn, en in eps:
        if db.scalar(select(Season).where(Season.series_id == s.id, Season.season_number == sn)) is None:
            db.add(Season(series_id=s.id, season_number=sn))
        e = Episode(series_id=s.id, season_number=sn, episode_number=en)
        db.add(e)
        db.flush()
        if lib is not None:
            files.append(_file(db, MediaKind.episode, e.id, f"{root}\\{folder}\\S{sn:02d}E{en:02d}.mkv", lib))
    return s, files


def _spayload(sid, title, root, folder):
    return {"id": sid, "title": title, "path": f"{root}\\{folder}"}


def test_the_series_folder_finds_the_one_scan_series_that_owns_files_under_it(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    scan, _ = _series(db, "Doctor Who 2005", a, TA, folder="Doctor Who (2005)")
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(7, "Doctor Who", TA, "Doctor Who (2005)"), stats, paths=[])
    db.flush()

    assert out.id == scan.id and out.sonarr_id == 7
    assert _count(db, Series) == 1 and stats.conflicts == 0 and stats.matched_by_name == 0


def test_the_series_folder_folds_a_file_less_sonarr_row_into_the_scan_series_of_that_folder(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    arr_row = Series(title="Doctor Who", sonarr_id=7)
    db.add(arr_row)
    scan, files = _series(db, "Doctor Who 2005", a, TA, folder="Doctor Who (2005)")
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(7, "Doctor Who", TA, "Doctor Who (2005)"), stats, paths=[])
    db.flush()

    assert _count(db, Series) == 1 and stats.folded == 1 and out.sonarr_id == 7
    owners = {e.id for e in db.scalars(select(Episode).where(Episode.series_id == out.id))}
    assert db.get(MediaFile, files[0].id).ref_id in owners


def test_a_folder_shared_by_two_series_is_ambiguous_and_adopts_neither(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    s1, _ = _series(db, "Show One", a, TA, folder="Shows", eps=((1, 1),))
    s2, _ = _series(db, "Show Two", a, TA, folder="Shows", eps=((1, 2),))
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(7, "Anthology", TA, "Shows"), stats, paths=[])
    db.flush()

    assert out.id not in (s1.id, s2.id) and _count(db, Series) == 3
    assert stats.ambiguous == 1 and stats.conflicts == 0
    assert db.get(Series, s1.id).sonarr_id is None and db.get(Series, s2.id).sonarr_id is None


def test_a_folder_in_another_library_is_not_used(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    other, _ = _series(db, "Fargo Original", b, TB, folder="Fargo")
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[])
    db.flush()
    assert out.id != other.id and _count(db, Series) == 2 and db.get(Series, other.id).sonarr_id is None


def test_a_sibling_folder_with_the_same_prefix_is_not_the_series_folder(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    other, _ = _series(db, "Fargo Two", a, TA, folder="Fargo 2")
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[])
    db.flush()
    assert out.id != other.id and _count(db, Series) == 2


def test_an_unresolved_library_defers_the_record_and_never_lets_the_folder_decide(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    scan, _ = _series(db, "Fargo Scan", a, ELSEWHERE, folder="Fargo")   # files under a folder no library holds
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", ELSEWHERE, "Fargo"), stats, paths=[])
    db.flush()
    assert out is None and stats.unresolved_library == 1 and _count(db, Series) == 1
    assert db.get(Series, scan.id).sonarr_id is None


def test_files_stamped_with_no_library_never_let_the_folder_decide(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    scan, files = _series(db, "Fargo Scan", a, TA, folder="Fargo")
    files[0].library_id = None
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[])
    db.flush()
    assert out.id != scan.id and _count(db, Series) == 2


def test_music_files_under_the_folder_never_decide(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    s, _ = _series(db, "Fargo Scan", a, TA, folder="Fargo", eps=())
    _file(db, MediaKind.track, s.id, f"{TA}\\Fargo\\01 Theme.flac", a)   # a shared row of another kind
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[])
    db.flush()
    assert out.id != s.id and _count(db, Series) == 2


def test_the_folder_owner_with_another_sonarr_id_is_a_reported_conflict(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    scan, _ = _series(db, "Fargo Scan", a, TA, folder="Fargo", sonarr_id=9)
    before = _snapshot(db)
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[])
    db.flush()
    assert out is None and stats.conflicts == 1 and "sonarr_id" in stats.conflict_samples[0]
    assert _snapshot(db) == before and _count(db, Series) == 1


def test_reported_episode_file_paths_still_take_the_place_of_the_folder(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    folder_owner, _ = _series(db, "Fargo Scan", a, TA, folder="Fargo")
    stats = sync.SyncStats()
    # Sonarr names an episode file nobody owns: the folder is not consulted when paths are present
    out = sync._upsert_series(db, _spayload(7, "Fargo", TA, "Fargo"), stats, paths=[f"{TA}\\Fargo\\S09E09.mkv"])
    db.flush()
    assert out.id != folder_owner.id and _count(db, Series) == 2


def test_the_folder_match_is_the_same_on_every_rerun(db_session):
    db = db_session
    a, b = _two_libraries(db, LibraryKind.tv, TA, TB)
    scan, _ = _series(db, "Doctor Who 2005", a, TA, folder="Doctor Who (2005)")
    payload = _spayload(7, "Doctor Who", TA, "Doctor Who (2005)")
    sync._upsert_series(db, payload, sync.SyncStats(), paths=[])
    db.flush()
    after_first = _snapshot(db)
    for _n in (1, 2):
        out = sync._upsert_series(db, payload, sync.SyncStats(), paths=[])
        db.flush()
        assert out.id == scan.id and _snapshot(db) == after_first and _count(db, Series) == 1
