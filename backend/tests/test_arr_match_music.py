"""Lidarr details onto folder-scan rows: collect every candidate, then decide (spec v2 3.1-3.3).
The details stage never writes `media_files`. Calls `sync._upsert_*` / `_sync_one_artist` on the in-memory database.
"""
from __future__ import annotations

from sqlalchemy import func, select

import pytest

from app.config import settings
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.music import Album, Artist, Track
from app.services import app_settings, fold, sync

LIB = r"\\nas\media\Music"


def _scan(db, artist, album, tracks, *, lidarr_id=None, mbid=None):
    """A folder-scan artist with one album and ready track files. tracks: [(number, title)]."""
    ar = Artist(name=artist, lidarr_id=lidarr_id, mbid=mbid)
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
        f = MediaFile(kind=MediaKind.track, ref_id=t.id, path=f"{LIB}\\{artist}\\{album}\\{n:02d} {title}.flac",
                      scan_state=ScanState.ready)
        db.add(f)
        db.flush()
        files[n] = (t, f)
    return ar, al, files


def _path(artist, album, n, title):
    return f"{LIB}\\{artist}\\{album}\\{n:02d} {title}.flac"


class _Lidarr:
    def __init__(self, artist_id, album_id, tracks, artist):
        self.files = [{"id": 100 + n, "path": _path(artist, tracks["album"], n, t)} for n, t in tracks["rows"]]
        self.albums = [{"id": album_id, "title": tracks["album"], "foreignAlbumId": tracks.get("album_mbid")}]
        self.tracks = [{"id": 200 + n, "title": t, "trackNumber": str(n), "mediumNumber": 1, "hasFile": True,
                        "trackFileId": 100 + n} for n, t in tracks["rows"]]

    def list_track_files(self, _id):
        return self.files

    def list_albums(self, _id):
        return self.albums

    def list_tracks(self, _id):
        return self.tracks


def _counts(db):
    return tuple(db.scalar(select(func.count()).select_from(t)) for t in (Artist, Album, Track, MediaFile))


def _file_ids(db):
    return sorted((str(f.id), f.path, f.scan_state.value) for f in db.scalars(select(MediaFile)).all())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "path_rewrite_rules", "")


def test_a_fileless_lidarr_artist_and_the_scan_artist_that_owns_the_files_become_one_row(db_session):
    """On 2ef3554 the lidarr-id lookup stops at the file-less row and the scan row stays beside it."""
    db = db_session
    db.add(Artist(name="Duran Duran", lidarr_id=5))
    scan, alb, files = _scan(db, "Duran Duran", "Rio", [(1, "Rio"), (2, "Hungry Like The Wolf")])
    before = _file_ids(db)
    stats = sync.SyncStats()
    paths = [_path("Duran Duran", "Rio", 1, "Rio"), _path("Duran Duran", "Rio", 2, "Hungry Like The Wolf")]

    out = sync._upsert_artist(db, {"id": 5, "artistName": "Duran Duran", "foreignArtistId": "mb-dd"}, stats, paths=paths)
    db.flush()

    rows = db.scalars(select(Artist)).all()
    assert len(rows) == 1 and rows[0].lidarr_id == 5 and rows[0].mbid == "mb-dd" and out.id == rows[0].id
    assert stats.folded == 1 and stats.conflicts == 0
    assert _file_ids(db) == before and db.scalar(select(func.count()).select_from(Track)) == 2


def test_the_whole_artist_tree_adopts_the_scan_rows_and_a_rerun_changes_nothing(db_session):
    db = db_session
    scan, alb, files = _scan(db, "Duran Duran", "Rio", [(1, "Rio"), (2, "Hungry Like The Wolf")])
    track_ids = {n: t.id for n, (t, f) in files.items()}
    before = _file_ids(db)
    lc = _Lidarr(5, 15, {"album": "Rio", "rows": [(1, "Rio"), (2, "Hungry Like The Wolf")], "album_mbid": "mb-rio"}, "Duran Duran")
    payload = {"id": 5, "artistName": "Duran Duran", "foreignArtistId": "mb-dd"}

    a = sync._sync_one_artist(db, lc, payload, sync.SyncStats(), throttle=False)
    db.flush()
    assert a.id == scan.id and a.lidarr_id == 5
    assert _counts(db) == (1, 1, 2, 2) and _file_ids(db) == before
    assert db.scalar(select(Album.mbid)) == "mb-rio"
    assert {t.id for t in db.scalars(select(Track)).all()} == set(track_ids.values())
    snap = (_counts(db), _file_ids(db), len(app_settings.get(db, fold.JOURNAL_KEY) or {}))
    for _ in range(2):
        s = sync.SyncStats()
        sync._sync_one_artist(db, lc, payload, s, throttle=False)
        db.flush()
        assert (_counts(db), _file_ids(db), len(app_settings.get(db, fold.JOURNAL_KEY) or {})) == snap
        assert s.folded == 0 and s.conflicts == 0


def test_two_scan_rows_for_one_album_fold_when_lidarr_reports_both_files(db_session):
    """Scan made an artist twice (a typo spelling); Lidarr's tracks tie them together by path."""
    db = db_session
    a1, al1, f1 = _scan(db, "Duran Duran", "Rio", [(1, "Rio")])
    a2, al2, f2 = _scan(db, "Duran Duran ", "Rio", [(2, "Hungry Like The Wolf")])
    paths = [f1[1][1].path, f2[2][1].path]
    stats = sync.SyncStats()
    sync._upsert_artist(db, {"id": 5, "artistName": "Duran Duran", "foreignArtistId": "mb-dd"}, stats, paths=paths)
    db.flush()
    assert db.scalar(select(func.count()).select_from(Artist)) == 1 and stats.folded == 1
    assert db.scalar(select(func.count()).select_from(Album)) == 1       # same title: the albums folded too
    assert db.scalar(select(func.count()).select_from(Track)) == 2 and db.scalar(select(func.count()).select_from(MediaFile)) == 2


def test_a_scan_artist_with_another_lidarr_id_is_refused_and_both_rows_stay(db_session):
    db = db_session
    db.add(Artist(name="Duran Duran", lidarr_id=5))
    scan, alb, files = _scan(db, "Duran Duran", "Rio", [(1, "Rio")], lidarr_id=6)
    before = _counts(db)
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 5, "artistName": "Duran Duran"}, stats, paths=[files[1][1].path])
    db.flush()
    assert out is None and stats.conflicts == 1 and stats.folded == 0 and "lidarr_id" in stats.conflict_samples[0]
    assert _counts(db) == before


def test_artists_with_different_mbids_and_one_name_are_never_adopted_or_folded(db_session):
    db = db_session
    _scan(db, "Genesis", "Foxtrot", [(1, "Watcher")], mbid="mb-genesis-uk")
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 9, "artistName": "Genesis", "foreignArtistId": "mb-genesis-other"}, stats, paths=[])
    db.flush()
    assert db.scalar(select(func.count()).select_from(Artist)) == 2 and stats.folded == 0 and stats.matched_by_name == 0
    assert out.mbid == "mb-genesis-other"


def test_a_name_match_adopts_one_unclaimed_artist_and_ambiguity_adopts_none(db_session):
    db = db_session
    one, _, _ = _scan(db, "Blur", "Parklife", [(1, "Girls")])
    stats = sync.SyncStats()
    assert sync._upsert_artist(db, {"id": 3, "artistName": "Blur"}, stats, paths=[]).id == one.id and stats.matched_by_name == 1
    _scan(db, "Oasis", "A", [(1, "x")])
    _scan(db, "oasis", "B", [(1, "y")])
    s2 = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 4, "artistName": "Oasis"}, s2, paths=[])
    db.flush()
    assert out.lidarr_id == 4 and s2.ambiguous == 1 and s2.folded == 0
    assert db.scalar(select(func.count()).select_from(Artist).where(Artist.name.in_(["Oasis", "oasis"]))) == 3


def test_a_track_whose_key_row_has_another_mbid_is_refused_not_overwritten(db_session):
    db = db_session
    scan, alb, files = _scan(db, "Blur", "Parklife", [(1, "Girls")])
    t = files[1][0]
    t.mbid = "mb-t-old"
    db.flush()
    stats = sync.SyncStats()
    out = sync._upsert_track(db, alb, {"id": 1, "title": "Girls & Boys", "trackNumber": "1", "mediumNumber": 1,
                                       "foreignTrackId": "mb-t-new"}, {}, stats)
    assert out is None and stats.conflicts == 1
    assert db.get(Track, t.id).mbid == "mb-t-old" and db.scalar(select(func.count()).select_from(Track)) == 1


def test_the_track_and_album_upserts_never_write_media_files(db_session):
    db = db_session
    ar = Artist(name="A")
    db.add(ar)
    db.flush()
    stats = sync.SyncStats()
    alb = sync._upsert_album(db, ar, {"id": 1, "title": "X"}, stats, paths=[])
    sync._upsert_track(db, alb, {"id": 1, "title": "T", "trackNumber": "1", "mediumNumber": 1, "hasFile": True, "trackFileId": 9},
                       {9: {"id": 9, "path": f"{LIB}\\A\\X\\01 T.flac", "size": 5}}, stats)
    db.flush()
    assert db.scalar(select(func.count()).select_from(MediaFile)) == 0 and db.scalar(select(func.count()).select_from(Track)) == 1


def test_a_failed_artist_fold_rolls_back_and_counts(db_session, monkeypatch):
    db = db_session
    db.add(Artist(name="Duran Duran", lidarr_id=5))
    scan, alb, files = _scan(db, "Duran Duran", "Rio", [(1, "Rio")])
    db.commit()

    def boom(*a, **k):
        raise RuntimeError("injected")
    monkeypatch.setattr(fold, "journal", boom)
    stats = sync.SyncStats()
    out = sync._upsert_artist(db, {"id": 5, "artistName": "Duran Duran"}, stats, paths=[files[1][1].path])
    db.flush()
    assert out is None and stats.fold_failed == 1
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Artist)) == 2
    assert db.get(MediaFile, files[1][1].id).ref_id == files[1][0].id
