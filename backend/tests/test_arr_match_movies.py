"""Radarr details onto folder-scan rows: collect every candidate, then decide
(spec v2 3.1). The details stage never writes `media_files`.

Calls `sync._upsert_movie` directly on the in-memory database.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.services import path_key, sync

LIB = r"\\nas\media\Movies"


def _scan_row(db, title, year, name, *, radarr_id=None, tmdb_id=None, state=ScanState.ready):
    m = Movie(title=title, year=year, radarr_id=radarr_id, tmdb_id=tmdb_id)
    db.add(m)
    db.flush()
    f = MediaFile(kind=MediaKind.movie, ref_id=m.id, path=f"{LIB}\\{name}", scan_state=state)
    db.add(f)
    db.flush()
    return m, f


def _payload(rid, title, year, name=None, *, tmdb=None, has_file=True):
    p = {"id": rid, "title": title, "year": year, "tmdbId": tmdb, "hasFile": has_file}
    if name:
        p["movieFile"] = {"path": f"{LIB}\\{name}".replace("\\", "/") if False else f"{LIB}\\{name}", "size": 1}
    return p


def _counts(db):
    return tuple(db.scalar(select(func.count()).select_from(t)) for t in (Movie, MediaFile))


def _file_snapshot(db):
    return sorted(
        (str(f.id), f.path, f.scan_state.value, str(f.ref_id) if f.ref_id else None)
        for f in db.scalars(select(MediaFile)).all()
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "path_rewrite_rules", "")


def test_a_fileless_arr_row_and_the_scan_row_that_owns_the_file_become_one_row(db_session):
    """On 2ef3554 the id-first early stop kept both rows."""
    db = db_session
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    scan, f = _scan_row(db, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv")
    db.flush()
    fid = f.id
    stats = sync.SyncStats()

    sync._upsert_movie(db, _payload(5, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv"), stats)
    db.flush()

    movies = db.scalars(select(Movie)).all()
    assert len(movies) == 1 and movies[0].radarr_id == 5
    mf = db.scalar(select(MediaFile))
    assert mf.id == fid and mf.ref_id == movies[0].id and mf.scan_state == ScanState.ready
    assert stats.folded == 1 and stats.conflicts == 0


def test_a_later_pass_and_a_rerun_change_nothing(db_session):
    db = db_session
    _scan_row(db, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv")
    payload = _payload(5, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv", tmdb=949)
    sync._upsert_movie(db, payload, sync.SyncStats())
    db.flush()
    after_first = (_counts(db), _file_snapshot(db))
    for _ in range(2):
        stats = sync.SyncStats()
        sync._upsert_movie(db, payload, stats)
        db.flush()
        assert (_counts(db), _file_snapshot(db)) == after_first
        assert stats.folded == 0 and stats.conflicts == 0
    m = db.scalar(select(Movie))
    assert (m.radarr_id, m.tmdb_id) == (5, 949)


def test_a_different_radarr_id_on_the_path_owner_is_refused_not_folded(db_session):
    db = db_session
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    _scan_row(db, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv", radarr_id=6)
    db.flush()
    before = (_counts(db), _file_snapshot(db))
    stats = sync.SyncStats()

    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, "Heat (1995)\\Heat (1995).mkv"), stats)

    assert out is None
    assert stats.conflicts == 1 and "radarr_id" in stats.conflict_samples[0]
    assert (_counts(db), _file_snapshot(db)) == before
    assert sorted(m.radarr_id for m in db.scalars(select(Movie)).all()) == [5, 6]


def test_two_different_tmdb_ids_are_never_folded(db_session):
    db = db_session
    _scan_row(db, "Heat", 1995, "a\\Heat.mkv", tmdb_id=111)
    sync._upsert_movie(db, _payload(7, "Heat", 1995, "b\\Heat.mkv", tmdb=222), sync.SyncStats())
    db.flush()
    assert db.scalar(select(func.count()).select_from(Movie)) == 2


def test_title_only_candidates_are_ambiguous_nothing_is_merged(db_session):
    db = db_session
    _scan_row(db, "Heat", 1995, "one\\Heat.mkv")
    _scan_row(db, "Heat", 1995, "two\\Heat.mkv")
    stats = sync.SyncStats()
    sync._upsert_movie(db, _payload(9, "Heat", 1995), stats)
    db.flush()
    assert stats.ambiguous == 1 and stats.matched_by_name == 0
    assert db.scalar(select(func.count()).select_from(Movie)) == 3, "its own file-less row; nothing folded"
    assert db.scalar(select(func.count()).select_from(MediaFile)) == 2


def test_a_single_title_and_year_match_is_adopted_and_counted_apart(db_session):
    db = db_session
    scan, _ = _scan_row(db, "The Heat", 1995, "x\\Heat.mkv")
    stats = sync.SyncStats()
    sync._upsert_movie(db, _payload(9, "Heat", 1995), stats)
    db.flush()
    assert stats.matched_by_name == 1
    assert db.get(Movie, scan.id).radarr_id == 9


def test_an_id_is_never_nulled_or_overwritten(db_session):
    db = db_session
    scan, _ = _scan_row(db, "Heat", 1995, "x\\Heat.mkv", tmdb_id=949)
    sync._upsert_movie(db, _payload(5, "Heat", 1995, "x\\Heat.mkv", tmdb=None), sync.SyncStats())
    db.flush()
    row = db.scalar(select(Movie))
    assert row.tmdb_id == 949 and row.radarr_id == 5


def _check_files_untouched(db, before):
    assert _file_snapshot(db) == before, "the details stage changed media_files"


def test_details_never_write_or_mark_files_second_version_survives(db_session):
    db = db_session
    scan, f1 = _scan_row(db, "Heat", 1995, "v1\\Heat.mkv")
    f2 = MediaFile(kind=MediaKind.movie, ref_id=scan.id, path=f"{LIB}\\v2\\Heat.mkv", scan_state=ScanState.ready)
    db.add(f2)
    db.flush()
    before = _file_snapshot(db)
    payload = _payload(5, "Heat", 1995, "v1\\Heat.mkv", has_file=False)
    sync._upsert_movie(db, payload, sync.SyncStats())
    db.flush()
    _check_files_untouched(db, before)
    assert db.scalar(select(Movie)).radarr_id == 5


def test_negative_control_re_enabling_mark_missing_fails_the_files_check(db_session, monkeypatch):
    """A test-only monkeypatch that puts the old `_mark_missing_for_ref` back
    must make the check above fail: the check really sees the old behaviour."""
    db = db_session
    scan, _ = _scan_row(db, "Heat", 1995, "v1\\Heat.mkv")
    before = _file_snapshot(db)
    real = sync._upsert_movie

    def old_style(db_, payload, stats, **kw):
        movie = real(db_, payload, stats, **kw)
        if not payload.get("hasFile") and movie is not None:
            sync._mark_missing_for_ref(db_, MediaKind.movie, movie.id, stats)
        return movie

    monkeypatch.setattr(sync, "_upsert_movie", old_style)
    sync._upsert_movie(db, _payload(5, "Heat", 1995, "v1\\Heat.mkv", has_file=False), sync.SyncStats())
    db.flush()
    with pytest.raises(AssertionError):
        _check_files_untouched(db, before)


def test_a_failed_fold_rolls_back_to_the_savepoint_and_counts(db_session, monkeypatch):
    from app.services import movie_versions
    db = db_session
    arr_row = Movie(title="Heat", year=1995, radarr_id=5)
    db.add(arr_row)
    scan, f = _scan_row(db, "Heat", 1995, "x\\Heat.mkv")
    db.flush()

    def boom(*a, **k):
        raise RuntimeError("injected")

    monkeypatch.setattr(movie_versions, "_fold", boom)
    stats = sync.SyncStats()
    out = sync._upsert_movie(db, _payload(5, "Heat", 1995, "x\\Heat.mkv"), stats)
    db.flush()
    assert out is None and stats.fold_failed == 1
    assert db.scalar(select(func.count()).select_from(Movie)) == 2
    assert db.get(MediaFile, f.id).ref_id == scan.id


# ----------------------------------------------------------------- the shared path key
@pytest.mark.parametrize("a,b", [
    (r"\\nas\media\Movies\X.mkv", r"//NAS/MEDIA/movies/x.mkv"),
    (r"D:\Movies\X.mkv", "d:/movies/x.MKV"),
    (r"D:\Movies\X.mkv", "D:\\Movies\\X.mkv\\"),
])
def test_path_key_matches_drive_unc_and_case(a, b):
    assert path_key.path_key(a) == path_key.path_key(b)


def test_path_key_follows_a_saved_mapping(db_session, monkeypatch):
    from app.services import path_map
    monkeypatch.setattr(settings, "path_rewrite_rules", r"N:=\\nas\media")
    monkeypatch.setattr(path_map, "_RULES_CACHE", None)
    try:
        assert path_key.arr_path_key(db_session, r"N:\Movies\X.mkv") == path_key.path_key(r"\\nas\media\Movies\X.mkv")
    finally:
        monkeypatch.setattr(path_map, "_RULES_CACHE", None)


def test_owner_rows_finds_a_file_whatever_the_spelling(db_session):
    db = db_session
    _, f = _scan_row(db, "Heat", 1995, "Heat (1995)\\Heat.mkv")
    got = path_key.owner_rows(db, MediaKind.movie, [r"//NAS/media/MOVIES/heat (1995)/HEAT.MKV"])
    assert [x.id for x in got] == [f.id]
    assert path_key.owner_rows(db, MediaKind.episode, [f.path]) == []
