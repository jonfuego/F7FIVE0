"""Jon's rule (2026-12-13): TV and music matching stays inside each library, for parents that already span two.

A series, artist or album made before the rule can own files in two libraries. The scan and the *arr details
stage must not attach anything new from either library to such a row by id, path or title, must make a
library-local row instead, must report the shared row with its libraries, and must not split, move or rewrite
the existing rows. Synthetic rows on the in-memory database and real empty files under tmp_path; nothing here
reads a live library.
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Season, Series
from app.services import ffprobe, scan_library, sync

MBID_X = "11111111-1111-4111-8111-111111111111"
MBID_Y = "22222222-2222-4222-8222-222222222222"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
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
            container="mkv", size_bytes=os.path.getsize(path), duration_sec=120, bitrate_kbps=1000,
            video_codec="h264", audio_codec="aac", audio_channels=2, width=1920, height=1080)

    monkeypatch.setattr(ffprobe, "probe", probe)


@pytest.fixture()
def system_user(db_session):
    from app.models.user import User
    from app.services.art import SYSTEM_USER_ID
    db_session.add(User(id=SYSTEM_USER_ID, username="system", display_name="System",
                        password_hash="!", role="admin", is_active=False))
    db_session.flush()


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 16)
    return str(path)


def _libraries(db, kind, root_a, root_b):
    a = Library(name="Library A", kind=kind, sort_order=0)
    b = Library(name="Library B", kind=kind, sort_order=1)
    db.add_all([a, b])
    db.flush()
    db.add_all([LibraryFolder(library_id=a.id, path=str(root_a)), LibraryFolder(library_id=b.id, path=str(root_b))])
    db.flush()
    return a, b


def _file(db, kind, ref_id, path, lib):
    f = MediaFile(kind=kind, ref_id=ref_id, path=path, library_id=lib.id, scan_state=ScanState.ready)
    db.add(f)
    db.flush()
    return f


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def _tv_state(db):
    return (
        sorted((str(s.id), s.title, s.tmdb_id, s.tvdb_id, s.sonarr_id) for s in db.scalars(select(Series)).all()),
        sorted((str(e.id), str(e.series_id), e.season_number, e.episode_number) for e in db.scalars(select(Episode)).all()),
        sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all()),
    )


def _music_state(db):
    return (
        sorted((str(a.id), a.name, a.mbid, a.lidarr_id) for a in db.scalars(select(Artist)).all()),
        sorted((str(a.id), str(a.artist_id), a.title, a.mbid) for a in db.scalars(select(Album)).all()),
        sorted((str(t.id), str(t.album_id), t.title, t.track_number) for t in db.scalars(select(Track)).all()),
        sorted((str(f.id), f.path, str(f.ref_id), str(f.library_id)) for f in db.scalars(select(MediaFile)).all()),
    )


# ---------------------------------------------------------------------------
# TV: an already-shared series through the scan
# ---------------------------------------------------------------------------
@pytest.fixture()
def shared_tv(db_session, tmp_path, system_user):
    """What the old scan left behind: one series with episode 1 in library A and episode 2 in library B."""
    db = db_session
    root_a, root_b = tmp_path / "tv-a", tmp_path / "tv-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a, lib_b = _libraries(db, LibraryKind.tv, root_a, root_b)
    series = Series(title="Some Show", tmdb_id=1399)
    db.add(series)
    db.flush()
    db.add(Season(series_id=series.id, season_number=1))
    files = {}
    for number, root, lib in ((1, root_a, lib_a), (2, root_b, lib_b)):
        ep = Episode(series_id=series.id, season_number=1, episode_number=number)
        db.add(ep)
        db.flush()
        path = _touch(root / "Some Show (2020) [tmdbid-1399]" / "Season 01" / f"Some Show - S01E0{number}.mkv")
        files[number] = _file(db, MediaKind.episode, ep.id, scan_library._store_path(path), lib)
    return series, files, (root_a, root_b), (lib_a, lib_b)


def test_scan_leaves_a_shared_series_alone_and_puts_new_files_on_a_row_of_their_own_library(db_session, shared_tv):
    db = db_session
    series, files, (root_a, root_b), (lib_a, lib_b) = shared_tv
    _touch(root_a / "Some Show (2020) [tmdbid-1399]" / "Season 01" / "Some Show - S01E03.mkv")
    _touch(root_b / "Some Show (2020) [tmdbid-1399]" / "Season 01" / "Some Show - S01E04.mkv")
    owner_before = {n: f.ref_id for n, f in files.items()}

    stats = scan_library.scan_tv(db)
    db.flush()

    # The shared row and its two files are exactly where they were.
    assert {n: db.get(MediaFile, f.id).ref_id for n, f in files.items()} == owner_before
    assert sorted(e.episode_number for e in db.scalars(select(Episode).where(Episode.series_id == series.id))) == [1, 2]
    assert db.get(Series, series.id).tmdb_id == 1399
    # Each library got a series of its own for what is new; the TMDB id stays with the shared row.
    others = db.scalars(select(Series).where(Series.id != series.id)).all()
    assert len(others) == 2 and all(s.title == "Some Show" and s.tmdb_id is None for s in others)
    by_lib = {}
    for s in others:
        eps = db.scalars(select(Episode).where(Episode.series_id == s.id)).all()
        assert len(eps) == 1
        mf = db.scalar(select(MediaFile).where(MediaFile.kind == MediaKind.episode, MediaFile.ref_id == eps[0].id))
        by_lib[mf.library_id] = eps[0].episode_number
    assert by_lib == {lib_a.id: 3, lib_b.id: 4}
    assert stats.series == 2 and stats.episodes == 2
    # The shared row is reported with its libraries.
    assert len(stats.warnings) == 1
    assert "Some Show" in stats.warnings[0] and str(series.id) in stats.warnings[0]
    assert "Library A" in stats.warnings[0] and "Library B" in stats.warnings[0]
    assert stats.warning_kinds == {stats.warnings[0]: "shared"}, "Admin tells a shared parent from a protected folder"


def test_a_second_scan_of_a_shared_series_changes_nothing_and_reports_it_again(db_session, shared_tv):
    db = db_session
    series, _files, (root_a, root_b), _libs = shared_tv
    _touch(root_a / "Some Show (2020) [tmdbid-1399]" / "Season 01" / "Some Show - S01E03.mkv")
    scan_library.scan_tv(db)
    db.flush()
    first = _tv_state(db)
    for _ in range(2):
        stats = scan_library.scan_tv(db)
        db.flush()
        assert _tv_state(db) == first
        assert stats.series == 0 and stats.episodes == 0 and len(stats.warnings) == 1


def test_a_shared_series_found_by_title_alone_is_not_used_either(db_session, shared_tv):
    db = db_session
    series, _files, (root_a, _root_b), _libs = shared_tv
    series.tmdb_id = None                      # no id: only the title could pick it
    db.flush()
    _touch(root_a / "Some Show (2020)" / "Season 01" / "Some Show - S01E05.mkv")

    scan_library.scan_tv(db)
    db.flush()

    assert _count(db, Series) == 2 and _count(db, Episode) == 3
    assert sorted(e.episode_number for e in db.scalars(select(Episode).where(Episode.series_id == series.id))) == [1, 2]


def test_scan_keeps_a_series_of_another_library_out_of_this_librarys_files(db_session, tmp_path, system_user):
    """The non-shared case: the series lives in library B only, library A has the same show."""
    db = db_session
    root_a, root_b = tmp_path / "tv-a", tmp_path / "tv-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a, lib_b = _libraries(db, LibraryKind.tv, root_a, root_b)
    _touch(root_b / "Some Show (2020) [tmdbid-1399]" / "Season 01" / "Some Show - S01E01.mkv")
    scan_library.scan_tv(db)
    db.flush()
    in_b = db.scalar(select(Series))
    assert in_b.tmdb_id == 1399

    _touch(root_a / "Some Show (2020) [tmdbid-1399]" / "Season 01" / "Some Show - S01E01.mkv")
    scan_library.scan_tv(db)
    db.flush()

    assert _count(db, Series) == 2
    local = db.scalar(select(Series).where(Series.id != in_b.id))
    assert local.tmdb_id is None and db.get(Series, in_b.id).tmdb_id == 1399
    libs = {e.series_id: db.scalar(select(MediaFile.library_id).where(MediaFile.ref_id == e.id)) for e in db.scalars(select(Episode))}
    assert libs == {in_b.id: lib_b.id, local.id: lib_a.id}


# ---------------------------------------------------------------------------
# TV: an already-shared series through the Sonarr details pass
# ---------------------------------------------------------------------------
TA, TB = r"\\nas\media\TV", r"\\nas\media\TV4K"


@pytest.fixture()
def shared_series_rows(db_session):
    db = db_session
    lib_a, lib_b = _libraries(db, LibraryKind.tv, TA, TB)
    series = Series(title="Doctor Who", tvdb_id=78804)
    db.add(series)
    db.flush()
    db.add(Season(series_id=series.id, season_number=1))
    files = {}
    for number, root, lib in ((1, TA, lib_a), (2, TB, lib_b)):
        ep = Episode(series_id=series.id, season_number=1, episode_number=number)
        db.add(ep)
        db.flush()
        files[number] = _file(db, MediaKind.episode, ep.id, f"{root}\\Doctor Who\\S01E0{number}.mkv", lib)
    return series, files


def _spayload(sid, root, **extra):
    return {"id": sid, "title": "Doctor Who", "path": f"{root}\\Doctor Who", **extra}


def test_sonarr_details_do_not_reach_a_shared_series_by_tvdb_id_path_or_title(db_session, shared_series_rows):
    db = db_session
    series, files = shared_series_rows
    before = _tv_state(db)
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(9, TA, tvdbId=78804), stats, paths=[files[1].path])
    db.flush()

    assert out is not None and out.id != series.id
    assert out.sonarr_id == 9 and out.tvdb_id is None, "the TVDB id stays with the shared row (unique)"
    assert _count(db, Series) == 2
    shared = db.get(Series, series.id)
    assert shared.sonarr_id is None and shared.tvdb_id == 78804
    after_rows = [r for r in _tv_state(db)[0] if r[0] != str(out.id)]
    assert after_rows == [r for r in before[0]], "the shared row is byte for byte what it was"
    assert _tv_state(db)[1:] == before[1:], "no episode and no file moved"
    assert stats.conflicts == 1 and len(stats.conflict_samples) == 1
    sample = stats.conflict_samples[0]
    assert str(series.id) in sample and "Library A" in sample and "Library B" in sample


def test_sonarr_details_by_title_alone_skip_a_shared_series_and_report_it(db_session, shared_series_rows):
    db = db_session
    series, _files = shared_series_rows
    series.tvdb_id = None
    db.flush()
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(9, TA), stats, paths=[])
    db.flush()

    assert out.id != series.id and _count(db, Series) == 2
    assert stats.matched_by_name == 0 and stats.conflicts == 1 and str(series.id) in stats.conflict_samples[0]


def test_a_sonarr_id_held_by_a_shared_series_refuses_the_record_and_reports_the_row(db_session, shared_series_rows):
    db = db_session
    series, files = shared_series_rows
    series.sonarr_id = 7
    db.flush()
    before = _tv_state(db)
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(7, TA), stats, paths=[files[1].path])
    db.flush()

    assert out is None
    assert _tv_state(db) == before and _count(db, Series) == 1
    assert stats.conflicts == 1 and len(stats.conflict_samples) == 1
    assert str(series.id) in stats.conflict_samples[0] and "Library B" in stats.conflict_samples[0]


def test_a_rerun_of_the_sonarr_pass_with_a_shared_series_adds_no_rows(db_session, shared_series_rows):
    db = db_session
    series, files = shared_series_rows
    payload = _spayload(9, TA, tvdbId=78804)
    sync._upsert_series(db, payload, sync.SyncStats(), paths=[files[1].path])
    db.flush()
    first = _tv_state(db)
    for _ in range(2):
        sync._upsert_series(db, payload, sync.SyncStats(), paths=[files[1].path])
        db.flush()
        assert _tv_state(db) == first
    assert _count(db, Series) == 2


def test_a_sonarr_id_held_by_a_series_of_another_library_is_refused(db_session):
    db = db_session
    lib_a, lib_b = _libraries(db, LibraryKind.tv, TA, TB)
    holder = Series(title="Doctor Who", sonarr_id=7)
    db.add(holder)
    db.flush()
    ep = Episode(series_id=holder.id, season_number=1, episode_number=1)
    db.add(ep)
    db.flush()
    _file(db, MediaKind.episode, ep.id, f"{TB}\\Doctor Who\\S01E01.mkv", lib_b)
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _spayload(7, TA), stats, paths=[])

    assert out is None and stats.conflicts == 1 and _count(db, Series) == 1


# ---------------------------------------------------------------------------
# Music: an already-shared artist and album through the scan
# ---------------------------------------------------------------------------
@pytest.fixture()
def shared_music(db_session, tmp_path, system_user):
    """One artist with an album whose track 1 is in library A and track 2 in library B (what the old scan made)."""
    db = db_session
    root_a, root_b = tmp_path / "music-a", tmp_path / "music-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a, lib_b = _libraries(db, LibraryKind.music, root_a, root_b)
    artist = Artist(name="Shared Artist", mbid=MBID_X)
    db.add(artist)
    db.flush()
    album = Album(artist_id=artist.id, title="Great Album", mbid=MBID_Y)
    db.add(album)
    db.flush()
    tracks, files = {}, {}
    for number, root, lib in ((1, root_a, lib_a), (2, root_b, lib_b)):
        t = Track(album_id=album.id, title=f"Song {number}", track_number=number, disc_number=1)
        db.add(t)
        db.flush()
        path = _touch(root / "Shared Artist" / "Great Album (2001)" / f"0{number} - Song {number}.flac")
        files[number] = _file(db, MediaKind.track, t.id, scan_library._store_path(path), lib)
        tracks[number] = t
    return artist, album, tracks, files, (root_a, root_b), (lib_a, lib_b)


def _tag_with_mbids(monkeypatch):
    def tags(_path):
        return {"albumartist": "Shared Artist", "album": "Great Album",
                "musicbrainz_albumartistid": MBID_X, "musicbrainz_releasegroupid": MBID_Y}
    monkeypatch.setattr(scan_library, "read_tags", tags)


def test_scan_leaves_a_shared_artist_and_album_alone_and_gives_new_tracks_a_row_of_their_library(
    db_session, shared_music, monkeypatch,
):
    db = db_session
    artist, album, tracks, files, (root_a, root_b), (lib_a, lib_b) = shared_music
    _tag_with_mbids(monkeypatch)                # the new files carry the shared row's MusicBrainz ids
    _touch(root_a / "Shared Artist" / "Great Album (2001)" / "03 - Song 3.flac")
    _touch(root_b / "Shared Artist" / "Great Album (2001)" / "04 - Song 4.flac")
    existing = {n: (t.album_id, files[n].ref_id) for n, t in tracks.items()}

    stats = scan_library.scan_music(db)
    db.flush()

    # The shared rows, their tracks and their files did not move.
    assert {n: (db.get(Track, t.id).album_id, db.get(MediaFile, files[n].id).ref_id) for n, t in tracks.items()} == existing
    assert db.get(Artist, artist.id).mbid == MBID_X and db.get(Album, album.id).mbid == MBID_Y
    assert _count(db, Track) == 4
    # A row of each library for the new tracks; the unique ids stay with the shared rows.
    local_artists = db.scalars(select(Artist).where(Artist.id != artist.id)).all()
    assert len(local_artists) == 2 and all(a.name == "Shared Artist" and a.mbid is None for a in local_artists)
    local_albums = db.scalars(select(Album).where(Album.id != album.id)).all()
    assert len(local_albums) == 2 and all(a.title == "Great Album" and a.mbid is None for a in local_albums)
    libs_by_track = {}
    for t in db.scalars(select(Track).where(Track.album_id != album.id)).all():
        mf = db.scalar(select(MediaFile).where(MediaFile.kind == MediaKind.track, MediaFile.ref_id == t.id))
        libs_by_track[t.track_number] = mf.library_id
    assert libs_by_track == {3: lib_a.id, 4: lib_b.id}
    assert stats.artists == 2 and stats.albums == 2 and stats.tracks == 2
    # The shared artist and the shared album are reported with their libraries.
    assert len(stats.warnings) == 2
    assert any("artist" in w and "Shared Artist" in w and str(artist.id) in w for w in stats.warnings)
    assert any("album" in w and "Great Album" in w and str(album.id) in w for w in stats.warnings)
    assert all("Library A" in w and "Library B" in w for w in stats.warnings)
    assert {stats.warning_kinds[w] for w in stats.warnings} == {"shared"}


def test_a_second_scan_of_a_shared_artist_changes_nothing_and_reports_it_again(db_session, shared_music, monkeypatch):
    db = db_session
    _artist, _album, _tracks, _files, (root_a, _root_b), _libs = shared_music
    _tag_with_mbids(monkeypatch)
    _touch(root_a / "Shared Artist" / "Great Album (2001)" / "03 - Song 3.flac")
    scan_library.scan_music(db)
    db.flush()
    first = _music_state(db)
    for _ in range(2):
        stats = scan_library.scan_music(db)
        db.flush()
        assert _music_state(db) == first
        assert stats.artists == 0 and stats.albums == 0 and stats.tracks == 0 and len(stats.warnings) == 2


def test_scan_keeps_an_artist_of_another_library_out_of_this_librarys_files(db_session, tmp_path, system_user, monkeypatch):
    """The non-shared case: the artist lives in library B only, library A has files with the same artist and MBID."""
    db = db_session
    root_a, root_b = tmp_path / "music-a", tmp_path / "music-b"
    root_a.mkdir()
    root_b.mkdir()
    lib_a, lib_b = _libraries(db, LibraryKind.music, root_a, root_b)
    _tag_with_mbids(monkeypatch)
    _touch(root_b / "Shared Artist" / "Great Album (2001)" / "01 - Song 1.flac")
    scan_library.scan_music(db)
    db.flush()
    in_b = db.scalar(select(Artist))
    assert in_b.mbid == MBID_X

    _touch(root_a / "Shared Artist" / "Great Album (2001)" / "01 - Song 1.flac")
    scan_library.scan_music(db)
    db.flush()

    assert _count(db, Artist) == 2 and _count(db, Album) == 2 and _count(db, Track) == 2
    assert db.get(Artist, in_b.id).mbid == MBID_X
    assert db.scalar(select(Artist).where(Artist.id != in_b.id)).mbid is None


# ---------------------------------------------------------------------------
# Music: an already-shared artist and album through the Lidarr details pass
# ---------------------------------------------------------------------------
UA, UB = r"\\nas\media\Music", r"\\nas\media\Music2"


@pytest.fixture()
def shared_music_rows(db_session):
    db = db_session
    lib_a, lib_b = _libraries(db, LibraryKind.music, UA, UB)
    artist = Artist(name="Blur", mbid="mb-blur")
    db.add(artist)
    db.flush()
    album = Album(artist_id=artist.id, title="Parklife", mbid="mb-album")
    db.add(album)
    db.flush()
    files = {}
    for number, root, lib in ((1, UA, lib_a), (2, UB, lib_b)):
        t = Track(album_id=album.id, title=f"Song {number}", track_number=number, disc_number=1)
        db.add(t)
        db.flush()
        files[number] = _file(db, MediaKind.track, t.id, f"{root}\\Blur\\Parklife\\0{number} Song {number}.flac", lib)
    return artist, album, files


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


def _artist_payload(lidarr_id=3):
    return {"id": lidarr_id, "artistName": "Blur", "foreignArtistId": "mb-blur", "path": f"{UA}\\Blur"}


def test_lidarr_details_do_not_reach_a_shared_artist_or_album_by_mbid_path_or_title(db_session, shared_music_rows):
    db = db_session
    artist, album, _files = shared_music_rows
    before = _music_state(db)
    stats = sync.SyncStats()

    out = sync._sync_one_artist(db, _Lidarr(UA), _artist_payload(), stats, throttle=False)
    db.flush()

    # A row of library A carries the Lidarr ids and the details; the shared rows are what they were.
    assert out is not None and out.id != artist.id and out.lidarr_id == 3 and out.mbid is None
    new_album = db.scalar(select(Album).where(Album.artist_id == out.id))
    assert new_album is not None and new_album.id != album.id and new_album.mbid is None
    after = _music_state(db)
    assert [r for r in after[0] if r[0] != str(out.id)] == before[0]
    assert [r for r in after[1] if r[0] != str(new_album.id)] == before[1]
    assert [r for r in after[2] if r[1] != str(new_album.id)] == before[2]
    assert after[3] == before[3], "no media file touched"
    # Both shared rows are reported with their libraries, once each.
    assert stats.conflicts == 2 and len(stats.conflict_samples) == 2
    assert any("artist" in s and str(artist.id) in s for s in stats.conflict_samples)
    assert any("album" in s and str(album.id) in s for s in stats.conflict_samples)
    assert all("Library A" in s and "Library B" in s for s in stats.conflict_samples)


def test_a_lidarr_id_held_by_a_shared_artist_refuses_the_record_and_reports_the_row(db_session, shared_music_rows):
    db = db_session
    artist, _album, _files = shared_music_rows
    artist.lidarr_id = 3
    db.flush()
    before = _music_state(db)
    stats = sync.SyncStats()

    out = sync._sync_one_artist(db, _Lidarr(UA), _artist_payload(), stats, throttle=False)
    db.flush()

    assert out is None
    assert _music_state(db) == before
    assert stats.conflicts == 1 and str(artist.id) in stats.conflict_samples[0] and "Library B" in stats.conflict_samples[0]


def test_a_rerun_of_the_lidarr_pass_with_a_shared_artist_adds_no_rows(db_session, shared_music_rows):
    db = db_session
    lc = _Lidarr(UA)
    sync._sync_one_artist(db, lc, _artist_payload(), sync.SyncStats(), throttle=False)
    db.flush()
    first = _music_state(db)
    for _ in range(2):
        sync._sync_one_artist(db, lc, _artist_payload(), sync.SyncStats(), throttle=False)
        db.flush()
        assert _music_state(db) == first
    assert _count(db, Artist) == 2 and _count(db, Album) == 2


def test_a_lidarr_id_held_by_an_artist_of_another_library_is_refused(db_session):
    db = db_session
    lib_a, lib_b = _libraries(db, LibraryKind.music, UA, UB)
    holder = Artist(name="Blur", lidarr_id=3)
    db.add(holder)
    db.flush()
    album = Album(artist_id=holder.id, title="Parklife")
    db.add(album)
    db.flush()
    t = Track(album_id=album.id, title="Song", track_number=1, disc_number=1)
    db.add(t)
    db.flush()
    _file(db, MediaKind.track, t.id, f"{UB}\\Blur\\Parklife\\01 Song.flac", lib_b)
    stats = sync.SyncStats()

    out = sync._sync_one_artist(db, _Lidarr(UA), _artist_payload(), stats, throttle=False)

    assert out is None and stats.conflicts == 1 and _count(db, Artist) == 1


# ---------------------------------------------------------------------------
# Report helper
# ---------------------------------------------------------------------------
def test_shared_parents_lists_only_rows_with_files_in_two_libraries(db_session, shared_series_rows):
    from app.services import library_scope

    db = db_session
    series, _files = shared_series_rows
    lone = Series(title="Lone")
    db.add(lone)
    db.flush()
    found = library_scope.shared_parents(db, "series")
    assert set(found) == {series.id} and len(found[series.id]) == 2
    assert library_scope.shared_parents(db, "artist") == {} and library_scope.shared_parents(db, "album") == {}
    assert library_scope.shared_notes(db, "series") == [library_scope.shared_why(db, "series", series.id, "Doctor Who", found[series.id])]
