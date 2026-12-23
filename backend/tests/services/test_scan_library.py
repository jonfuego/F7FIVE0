"""Folder scanner (no-*arr path) for movies, TV, and music."""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.art import ArtOverride
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Series
from app.services import ffprobe, scan_library
from app.services.scan_library import (
    normalize_mbid, parse_episode, parse_season_dir, parse_title_year,
    parse_tmdb_tag, parse_track_filename,
)


_UUID_A = "7d7a5fdd-0d04-4c36-8bee-906feeae239c"
_UUID_B = "fdc6fc49-9a35-4727-8a55-c3db6cd808b4"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name,title,year", [
    ("The Matrix (1999)", "The Matrix", 1999),
    ("The Matrix (1999) [1080p] {tmdb-603}", "The Matrix", 1999),
    ("The.Matrix.1999.1080p.BluRay.x264", "The Matrix", 1999),
    ("Blade Runner 2049 (2017)", "Blade Runner 2049", 2017),
    ("1917 (2019)", "1917", 2019),
    ("Heat", "Heat", None),
    ("Alien.1080p.BluRay", "Alien", None),
])
def test_parse_title_year(name, title, year):
    assert parse_title_year(name) == (title, year)


def test_parse_tmdb_tag():
    assert parse_tmdb_tag("Heat (1995) {tmdb-949}") == 949
    assert parse_tmdb_tag("Heat (1995) [tmdbid=949]") == 949
    assert parse_tmdb_tag("Heat (1995)") is None


@pytest.mark.parametrize("fname,expected", [
    ("Show - S01E02 - Pilot Part 2.mkv", (1, 2, "Pilot Part 2")),
    ("show.s03e10.720p.hdtv.mkv", (3, 10, None)),
    ("Show - S01E01E02 - Double.mkv", (1, 1, "Double")),
    ("Show 2x05 Title.mp4", (2, 5, "Title")),
    ("Show - Behind the scenes.mkv", None),
])
def test_parse_episode(fname, expected):
    assert parse_episode(fname) == expected


@pytest.mark.parametrize("name,expected", [
    ("Season 01", 1), ("season 3", 3), ("Specials", 0), ("Extras", None), ("S01", None),
])
def test_parse_season_dir(name, expected):
    assert parse_season_dir(name) == expected


@pytest.mark.parametrize("fname,expected", [
    ("01 - Intro.flac", (None, 1, "Intro")),
    ("2-05 Song.mp3", (2, 5, "Song")),
    ("07. Another.m4a", (None, 7, "Another")),
    ("No Number.mp3", (None, None, "No Number")),
])
def test_parse_track_filename(fname, expected):
    assert parse_track_filename(fname) == expected


@pytest.mark.parametrize("value,expected", [
    (_UUID_A, _UUID_A),
    (f"{_UUID_A} {_UUID_B}", _UUID_A),          # two ids joined by a space
    (f"{_UUID_A}/{_UUID_B}", _UUID_A),          # by a slash
    (f"{_UUID_A};{_UUID_B}", _UUID_A),          # by a semicolon
    (f"{_UUID_A},{_UUID_B}", _UUID_A),          # by a comma
    (f"  {_UUID_A}  ", _UUID_A),                # surrounding whitespace
    ([f"{_UUID_A} {_UUID_B}"], _UUID_A),        # a list value from the tag lib
    (f"not-a-uuid {_UUID_B}", _UUID_B),         # skip junk, keep the first UUID
    ("not-a-uuid", None),
    ("", None),
    (None, None),
    ([], None),
])
def test_normalize_mbid(value, expected):
    assert normalize_mbid(value) == expected


# ---------------------------------------------------------------------------
# DB scans against a temp library
# ---------------------------------------------------------------------------
def _touch(path: Path, size: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)


def _png(path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), (200, 100, 20)).save(buf, "PNG")
    path.write_bytes(buf.getvalue())


@pytest.fixture()
def fake_probe(monkeypatch):
    calls: list[str] = []

    def _probe(path, timeout=30.0):
        calls.append(path)
        if not os.path.exists(path):
            return None
        return ffprobe.ProbeResult(
            container=os.path.splitext(path)[1].lstrip("."), size_bytes=os.path.getsize(path),
            duration_sec=120, bitrate_kbps=1000, video_codec="h264", audio_codec="aac",
            audio_channels=2, width=1920, height=1080,
        )
    monkeypatch.setattr(ffprobe, "probe", _probe)
    # Enrichment is scheduled on a real scheduler in prod; no-op here.
    monkeypatch.setattr(scan_library.scheduler, "schedule_enrich_movie", lambda *_a, **_k: None)
    monkeypatch.setattr(scan_library.scheduler, "schedule_enrich_artist", lambda *_a, **_k: None)
    monkeypatch.setattr(scan_library.scheduler, "schedule_enrich_album", lambda *_a, **_k: None)
    return calls


@pytest.fixture()
def system_user(db_session):
    from app.models.user import User
    from app.services.art import SYSTEM_USER_ID
    db_session.add(User(id=SYSTEM_USER_ID, username="system", display_name="System",
                        password_hash="!", role="admin", is_active=False))
    db_session.flush()


@pytest.fixture()
def libs(tmp_path, monkeypatch):
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key", "tmdb_api_key"):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    monkeypatch.setattr(settings, "art_root", tmp_path / "art")
    roots = {k: tmp_path / k for k in ("movies", "tv", "music")}
    for k, p in roots.items():
        p.mkdir()
        monkeypatch.setattr(settings, f"library_root_{k}", str(p))
    return roots


def test_enabled_flags_follow_folders_not_arr_keys(libs, monkeypatch):
    assert scan_library.movies_enabled()
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key"):
        monkeypatch.setattr(settings, key, "abc")
    assert scan_library.movies_enabled()
    assert scan_library.tv_enabled()
    assert scan_library.music_enabled()
    monkeypatch.setattr(settings, "library_root_tv", "")
    assert not scan_library.tv_enabled()


def test_folder_remove_hides_files_with_key_saved(db_session, libs, fake_probe, system_user, monkeypatch):
    """The folder scan owns existence whatever the key says: removing a
    folder marks its files missing, adding it back restores them."""
    from app.services import library_folders
    monkeypatch.setattr(settings, "radarr_api_key", "abc")
    other = libs["movies"].parent / "movies-two"
    _touch(libs["movies"] / "Heat (1995).mkv")
    _touch(other / "Alien (1979).mkv")
    library_folders.save(db_session, {"movies": [str(libs["movies"]), str(other)]})
    scan_library.scan_movies(db_session)
    db_session.commit()
    states = lambda: {  # noqa: E731
        p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]: s
        for p, s in db_session.execute(select(MediaFile.path, MediaFile.scan_state)).all()
    }
    assert set(states().values()) == {ScanState.ready}
    library_folders.save(db_session, {"movies": [str(libs["movies"])]})
    got = states()
    assert got["Alien (1979).mkv"] == ScanState.missing
    assert got["Heat (1995).mkv"] == ScanState.ready
    library_folders.save(db_session, {"movies": [str(libs["movies"]), str(other)]})
    scan_library.scan_movies(db_session)
    assert set(states().values()) == {ScanState.ready}


def test_scan_movies(db_session, libs, fake_probe, system_user):
    root = libs["movies"]
    _touch(root / "Heat (1995)" / "Heat (1995).mkv", 100)
    _touch(root / "Heat (1995)" / "Heat (1995)-sample.mkv", 5)
    _touch(root / "Heat (1995)" / "Extras" / "Making of.mkv")
    _png(root / "Heat (1995)" / "poster.png")
    _touch(root / "Alien.1979.1080p.BluRay.mkv")

    stats = scan_library.scan_movies(db_session)
    movies = {m.title: m for m in db_session.scalars(select(Movie)).all()}
    assert set(movies) == {"Heat", "Alien"}
    assert movies["Heat"].year == 1995 and movies["Alien"].year == 1979
    assert stats.movies == 2 and stats.files_probed == 2
    art = db_session.get(ArtOverride, ("movie", movies["Heat"].id, "poster"))
    assert art is not None and art.source_kind == "local"

    # Rescan: nothing new, nothing re-probed.
    fake_probe.clear()
    stats = scan_library.scan_movies(db_session)
    assert stats.movies == 0 and fake_probe == []
    assert db_session.scalar(select(MediaFile).where(MediaFile.kind == MediaKind.movie).limit(1)) is not None

    # File disappears -> missing, row kept.
    os.remove(root / "Alien.1979.1080p.BluRay.mkv")
    scan_library.scan_movies(db_session)
    mf = db_session.scalar(select(MediaFile).where(MediaFile.ref_id == movies["Alien"].id))
    assert mf.scan_state == ScanState.missing


def test_scan_movies_never_overwrites_admin_art(db_session, libs, fake_probe, system_user):
    root = libs["movies"]
    _touch(root / "Heat (1995)" / "Heat (1995).mkv")
    scan_library.scan_movies(db_session)
    movie = db_session.scalar(select(Movie))
    from app.services.art import SYSTEM_USER_ID
    db_session.add(ArtOverride(entity_kind="movie", entity_id=movie.id, role="poster",
                               local_path="x.png", source_kind="upload", set_by=SYSTEM_USER_ID))
    db_session.flush()
    _png(root / "Heat (1995)" / "poster.png")
    scan_library.scan_movies(db_session)
    assert db_session.get(ArtOverride, ("movie", movie.id, "poster")).source_kind == "upload"


def test_scan_tv(db_session, libs, fake_probe, system_user):
    show = libs["tv"] / "Some Show (2020)"
    _touch(show / "Season 01" / "Some Show - S01E01 - Pilot.mkv")
    _touch(show / "Season 01" / "Some Show - S01E02 - Second.mkv")
    _touch(show / "Specials" / "Some Show - S00E01 - Special.mkv")
    _png(show / "poster.jpg".replace(".jpg", ".png"))

    stats = scan_library.scan_tv(db_session)
    series = db_session.scalar(select(Series))
    assert series.title == "Some Show"
    eps = db_session.scalars(select(Episode).order_by(Episode.season_number, Episode.episode_number)).all()
    assert [(e.season_number, e.episode_number, e.title) for e in eps] == [
        (0, 1, "Special"), (1, 1, "Pilot"), (1, 2, "Second"),
    ]
    assert stats.series == 1 and stats.episodes == 3
    assert db_session.get(ArtOverride, ("series", series.id, "poster")) is not None
    # Rescan keeps one series.
    scan_library.scan_tv(db_session)
    assert len(db_session.scalars(select(Series)).all()) == 1


def test_tv_scene_folders_group_under_one_show(db_session, libs, fake_probe, system_user):
    # Two top-level folders named with episode codes for the same show. Each
    # used to become its own one-episode series; now they collapse onto one.
    root = libs["tv"]
    _touch(root / "Smallville S04E02" / "Smallville S04E02.mkv")
    _touch(root / "Smallville.S04E04.1080p.WEB-DL" / "Smallville.S04E04.1080p.WEB-DL.mkv")

    stats = scan_library.scan_tv(db_session)
    series = db_session.scalars(select(Series)).all()
    assert len(series) == 1
    assert series[0].title == "Smallville"
    eps = db_session.scalars(
        select(Episode).order_by(Episode.season_number, Episode.episode_number)
    ).all()
    assert [(e.season_number, e.episode_number) for e in eps] == [(4, 2), (4, 4)]
    assert stats.series == 1 and stats.episodes == 2


def test_tv_rescan_moves_episodes_off_old_per_episode_series(
    db_session, libs, fake_probe, system_user, client,
):
    # Existing install: the old scanner made one show per scene folder. A
    # rescan with the grouping fix must move the episodes onto the one grouped
    # show, and the emptied old series must not be listed by /api/library/series.
    from datetime import datetime, timezone

    from app.models.tv import Season

    root = libs["tv"]
    f1 = root / "Smallville S04E02" / "Smallville S04E02.mkv"
    f2 = root / "Smallville.S04E04.1080p.WEB-DL" / "Smallville.S04E04.1080p.WEB-DL.mkv"
    _touch(f1)
    _touch(f2)

    old_series_ids = []
    for title, season, epnum, path in (
        ("Smallville S04E02", 4, 2, f1),
        ("Smallville S04E04", 4, 4, f2),
    ):
        s = Series(title=title)
        db_session.add(s)
        db_session.flush()
        old_series_ids.append(s.id)
        db_session.add(Season(series_id=s.id, season_number=season))
        ep = Episode(series_id=s.id, season_number=season, episode_number=epnum)
        db_session.add(ep)
        db_session.flush()
        db_session.add(MediaFile(
            kind=MediaKind.episode, ref_id=ep.id, path=str(path),
            scan_state=ScanState.ready, probed_at=datetime.now(timezone.utc),
        ))
    db_session.flush()
    assert len(db_session.scalars(select(Series)).all()) == 2

    scan_library.scan_tv(db_session)
    db_session.flush()

    grouped = db_session.scalars(
        select(Series).where(func.lower(Series.title) == "smallville")
    ).all()
    assert len(grouped) == 1
    eps = db_session.scalars(select(Episode).where(Episode.series_id == grouped[0].id)).all()
    assert sorted((e.season_number, e.episode_number) for e in eps) == [(4, 2), (4, 4)]
    # The old per-episode series kept no episodes.
    for sid in old_series_ids:
        assert db_session.scalars(select(Episode).where(Episode.series_id == sid)).all() == []

    # The series list (behind /api/library/series in the web BFF) drops the
    # emptied old series.
    resp = client.get("/api/series")
    assert resp.status_code == 200, resp.text
    assert [row["title"] for row in resp.json()] == ["Smallville"]


def test_scan_music_folder_names(db_session, libs, fake_probe, system_user):
    album_dir = libs["music"] / "Some Artist" / "Great Album (2001)"
    _touch(album_dir / "01 - Opener.flac")
    _touch(album_dir / "02 - Closer.flac")
    _touch(libs["music"] / "Some Artist" / "Double (1999)" / "CD2" / "01 - Disc Two.mp3")
    _png(album_dir / "cover.png")

    scan_library.scan_music(db_session)
    artist = db_session.scalar(select(Artist))
    assert artist.name == "Some Artist"
    albums = {a.title: a for a in db_session.scalars(select(Album)).all()}
    assert set(albums) == {"Great Album", "Double"}
    assert albums["Great Album"].release_date.year == 2001
    tracks = {t.title: t for t in db_session.scalars(select(Track)).all()}
    assert tracks["Opener"].track_number == 1 and tracks["Closer"].track_number == 2
    assert tracks["Disc Two"].disc_number == 2
    assert tracks["Opener"].duration_sec == 120
    assert db_session.get(ArtOverride, ("album", albums["Great Album"].id, "cover")) is not None


def test_scan_music_stores_first_mbid_when_tag_holds_two(db_session, libs, fake_probe, system_user, monkeypatch):
    # A collaboration track's musicbrainz_artistid tag holds two ids joined by a
    # space (73 chars). Artist.mbid is String(64); the whole id used to go in and
    # overflow the column. The first id must be stored, the second dropped.
    album_dir = libs["music"] / "Damon Albarn" / "Everyday Robots (2014)"
    _touch(album_dir / "01 - Lonely Press Play.flac")

    def tags(_path):
        return {
            "albumartist": "Damon Albarn",
            "album": "Everyday Robots",
            "title": "Lonely Press Play",
            "tracknumber": "1",
            "musicbrainz_albumartistid": f"{_UUID_A} {_UUID_B}",
            "musicbrainz_releasegroupid": f"{_UUID_A} {_UUID_B}",
            "musicbrainz_trackid": f"{_UUID_A} {_UUID_B}",
        }

    monkeypatch.setattr(scan_library, "read_tags", tags)
    scan_library.scan_music(db_session)

    artist = db_session.scalar(select(Artist))
    assert artist.name == "Damon Albarn"
    assert artist.mbid == _UUID_A
    album = db_session.scalar(select(Album))
    assert album.mbid == _UUID_A
    track = db_session.scalar(select(Track))
    assert track.mbid == _UUID_A


# ---------------------------------------------------------------------------
# Several folders per library
# ---------------------------------------------------------------------------
@pytest.fixture()
def two_movie_roots(libs, tmp_path, monkeypatch):
    a, b = libs["movies"], tmp_path / "movies-b"
    b.mkdir()
    monkeypatch.setattr(settings, "library_root_movies", f"{a}; {b}")
    return a, b


def test_movies_in_two_folders_of_one_library_are_one_movie(db_session, two_movie_roots, fake_probe, system_user):
    """L-08: a second copy in another folder of the same library is a second
    version (media file) of the one movie, not a second movie."""
    a, b = two_movie_roots
    _touch(a / "Heat (1995)" / "Heat (1995).mkv", 100)
    _png(a / "Heat (1995)" / "poster.png")
    _touch(b / "Heat (1995)" / "Heat (1995) 2160p.mkv", 200)
    _png(b / "Heat (1995)" / "poster.png")
    _touch(b / "Alien (1979)" / "Alien (1979).mkv")

    stats = scan_library.scan_movies(db_session)
    heats = db_session.scalars(select(Movie).where(Movie.title == "Heat")).all()
    assert len(heats) == 1 and stats.movies == 2
    heat = heats[0]
    files = db_session.scalars(select(MediaFile).where(MediaFile.ref_id == heat.id)).all()
    assert sorted(os.path.basename(f.path) for f in files) == ["Heat (1995) 2160p.mkv", "Heat (1995).mkv"]
    # The first folder's poster stays; the second folder's doesn't replace it.
    art = db_session.get(ArtOverride, ("movie", heat.id, "poster"))
    poster_ref = art.source_ref
    assert poster_ref.startswith(str(a / "Heat (1995)"))

    # Rescan is stable: one Heat, nothing re-probed, the poster not re-imported.
    fake_probe.clear()
    stats = scan_library.scan_movies(db_session)
    assert stats.movies == 0 and fake_probe == [] and stats.art_imported == 0
    assert len(db_session.scalars(select(Movie).where(Movie.title == "Heat")).all()) == 1
    assert db_session.get(ArtOverride, ("movie", heat.id, "poster")).source_ref == poster_ref


@pytest.fixture()
def two_movie_libraries(libs, tmp_path, db_session):
    """Two named movie libraries, one folder each."""
    from app.models.library import Library, LibraryFolder, LibraryKind
    a, b = libs["movies"], tmp_path / "movies-b"
    b.mkdir()
    for name, path in (("Movies", a), ("Kids", b)):
        lib = Library(name=name, kind=LibraryKind.movies, sort_order=0)
        db_session.add(lib)
        db_session.flush()
        db_session.add(LibraryFolder(library_id=lib.id, path=str(path)))
    db_session.flush()
    return a, b


def test_same_movie_in_two_libraries_stays_two_entries(db_session, two_movie_libraries, fake_probe, system_user):
    from app.services import movie_versions
    a, b = two_movie_libraries
    _touch(a / "Heat (1995)" / "Heat (1995).mkv")
    _touch(b / "Heat (1995)" / "Heat (1995).mkv")
    scan_library.scan_movies(db_session)
    heats = db_session.scalars(select(Movie).where(Movie.title == "Heat")).all()
    assert len(heats) == 2
    assert movie_versions.merge_twins(db_session) == 0
    assert len(db_session.scalars(select(Movie).where(Movie.title == "Heat")).all()) == 2


def test_duplicate_movie_in_another_library_copies_tmdb_details(db_session, two_movie_libraries, fake_probe, system_user):
    a, b = two_movie_libraries
    _touch(a / "Heat (1995)" / "Heat (1995).mkv")
    scan_library.scan_movies(db_session)
    first = db_session.scalar(select(Movie))
    first.tmdb_id, first.overview, first.runtime_min = 949, "Cops and robbers.", 170
    first.genres = ["Crime"]
    db_session.flush()

    _touch(b / "Heat (1995)" / "Heat (1995).mkv")
    scan_library.scan_movies(db_session)
    second = db_session.scalar(select(Movie).where(Movie.id != first.id))
    assert second.tmdb_id is None
    assert second.overview == "Cops and robbers." and second.runtime_min == 170 and second.genres == ["Crime"]


def test_same_movie_twice_in_one_folder_stays_one_entry(db_session, two_movie_roots, fake_probe, system_user):
    a, _b = two_movie_roots
    _touch(a / "Heat (1995).mkv")
    _touch(a / "Heat (1995) 1080p.mkv")
    scan_library.scan_movies(db_session)
    assert len(db_session.scalars(select(Movie)).all()) == 1


def test_offline_folder_keeps_its_files(db_session, two_movie_roots, fake_probe, system_user, monkeypatch, tmp_path):
    a, b = two_movie_roots
    _touch(a / "Heat (1995).mkv")
    _touch(b / "Alien (1979).mkv")
    scan_library.scan_movies(db_session)
    # Folder b goes away (NAS asleep): Alien's file is not marked missing.
    import shutil
    shutil.rmtree(b)
    scan_library.scan_movies(db_session)
    states = {mf.path.rsplit(os.sep, 1)[-1]: mf.scan_state for mf in db_session.scalars(select(MediaFile)).all()}
    assert states["Alien (1979).mkv"] == ScanState.ready
    # A file removed from a reachable folder still goes missing.
    os.remove(a / "Heat (1995).mkv")
    scan_library.scan_movies(db_session)
    states = {mf.path.rsplit(os.sep, 1)[-1]: mf.scan_state for mf in db_session.scalars(select(MediaFile)).all()}
    assert states["Heat (1995).mkv"] == ScanState.missing


def test_tv_merges_across_folders(db_session, libs, tmp_path, fake_probe, system_user, monkeypatch):
    a, b = libs["tv"], tmp_path / "tv-b"
    monkeypatch.setattr(settings, "library_root_tv", f"{a};{b}")
    _touch(a / "Some Show (2020)" / "Season 01" / "Some Show - S01E01.mkv")
    _touch(b / "Some Show (2020)" / "Season 02" / "Some Show - S02E01.mkv")
    _touch(b / "Some Show (2020)" / "Season 01" / "Some Show - S01E01.mkv")
    scan_library.scan_tv(db_session)
    assert len(db_session.scalars(select(Series)).all()) == 1
    eps = db_session.scalars(select(Episode)).all()
    assert sorted((e.season_number, e.episode_number) for e in eps) == [(1, 1), (2, 1)]
    s1e1 = next(e for e in eps if e.season_number == 1)
    files = db_session.scalars(select(MediaFile).where(MediaFile.ref_id == s1e1.id)).all()
    assert len(files) == 2


def test_music_merges_across_folders(db_session, libs, tmp_path, fake_probe, system_user, monkeypatch):
    a, b = libs["music"], tmp_path / "music-b"
    monkeypatch.setattr(settings, "library_root_music", f"{a};{b}")
    _touch(a / "Some Artist" / "First (2001)" / "01 - One.flac")
    _touch(b / "Some Artist" / "Second (2005)" / "01 - Two.flac")
    scan_library.scan_music(db_session)
    assert len(db_session.scalars(select(Artist)).all()) == 1
    assert {al.title for al in db_session.scalars(select(Album)).all()} == {"First", "Second"}


def test_folders_from_database_win_over_env(db_session, libs, tmp_path, fake_probe, system_user):
    from app.services import library_folders
    other = tmp_path / "db-movies"
    _touch(other / "Alien (1979).mkv")
    _touch(libs["movies"] / "Heat (1995).mkv")
    library_folders.save(db_session, {"movies": [str(other)]})
    scan_library.scan_movies(db_session)
    assert [m.title for m in db_session.scalars(select(Movie)).all()] == ["Alien"]
    # TV has no saved folders, so it is off even though .env sets one.
    assert not scan_library.tv_enabled(db_session)


def test_music_videos_two_folders_and_offline(db_session, tmp_path, fake_probe, system_user, monkeypatch):
    from app.models.music import MusicVideo
    from app.services import scan_music_videos
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    a, b = tmp_path / "mv-a", tmp_path / "mv-b"
    _touch(a / "Band" / "Live (2010)" / "01 - Song.mkv")
    _touch(b / "Band" / "Videos (2012)" / "01 - Other.mkv")
    monkeypatch.setattr(settings, "library_root_music_videos", f"{a};{b}")
    scan_music_videos.scan(db_session)
    assert len(db_session.scalars(select(Artist)).all()) == 1
    assert len(db_session.scalars(select(MusicVideo)).all()) == 2
    import shutil
    shutil.rmtree(b)
    scan_music_videos.scan(db_session)
    states = [mf.scan_state for mf in db_session.scalars(select(MediaFile).where(MediaFile.kind == MediaKind.music_video)).all()]
    assert ScanState.missing not in states


# ---------------------------------------------------------------------------
# Recycle folder is never scanned (criterion 19)
# ---------------------------------------------------------------------------

def test_movies_scan_skips_recycle_folder(db_session, libs, fake_probe, system_user):
    """Files inside .f7five0-recycle are never imported by the movies scan."""
    root = libs["movies"]
    # Normal movie
    _touch(root / "Heat (1995)" / "Heat (1995).mkv", 100)
    # File inside the recycle folder -- must not be imported
    _touch(root / ".f7five0-recycle" / "20991231T000000_old.mkv", 100)

    scan_library.scan_movies(db_session)
    movies = db_session.scalars(select(Movie)).all()
    assert len(movies) == 1
    assert movies[0].title == "Heat"
    # Only one media file should exist
    mfs = db_session.scalars(select(MediaFile)).all()
    assert len(mfs) == 1
    assert ".f7five0-recycle" not in mfs[0].path


def test_tv_scan_skips_recycle_folder(db_session, libs, fake_probe, system_user):
    """Files inside .f7five0-recycle are never imported by the TV scan."""
    root = libs["tv"]
    show = root / "Some Show (2020)"
    _touch(show / "Season 01" / "Some Show - S01E01 - Pilot.mkv")
    # File inside the recycle folder -- must not be imported
    _touch(root / ".f7five0-recycle" / "20991231T000000_old.mkv")

    scan_library.scan_tv(db_session)
    episodes = db_session.scalars(select(Episode)).all()
    assert len(episodes) == 1
    mfs = db_session.scalars(select(MediaFile)).all()
    recycle_paths = [mf.path for mf in mfs if ".f7five0-recycle" in mf.path]
    assert recycle_paths == []


def test_music_scan_skips_recycle_folder(db_session, libs, fake_probe, system_user):
    """Files inside .f7five0-recycle are never imported by the music scan."""
    from app.models.music import Track
    root = libs["music"]
    _touch(root / "Artist" / "Album (2020)" / "01 - Track.flac")
    # File inside the recycle folder -- must not be imported
    _touch(root / ".f7five0-recycle" / "20991231T000000_track.flac")

    scan_library.scan_music(db_session)
    tracks = db_session.scalars(select(Track)).all()
    assert len(tracks) == 1
    mfs = db_session.scalars(select(MediaFile)).all()
    recycle_paths = [mf.path for mf in mfs if ".f7five0-recycle" in mf.path]
    assert recycle_paths == []


def test_music_videos_scan_skips_recycle_folder(db_session, tmp_path, fake_probe, system_user, monkeypatch):
    """Files inside .f7five0-recycle are never imported by the music videos scan."""
    from app.models.music import MusicVideo
    from app.services import scan_music_videos
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    root = tmp_path / "mv-root"
    monkeypatch.setattr(settings, "library_root_music_videos", str(root))
    _touch(root / "Band" / "Live (2010)" / "01 - Song.mkv")
    # File inside the recycle folder -- must not be imported
    _touch(root / ".f7five0-recycle" / "20991231T000000_video.mkv")

    scan_music_videos.scan(db_session)
    mfs = db_session.scalars(select(MediaFile).where(MediaFile.kind == MediaKind.music_video)).all()
    recycle_paths = [mf.path for mf in mfs if ".f7five0-recycle" in mf.path]
    assert recycle_paths == []
    # The real video is still imported
    assert len(mfs) >= 1
