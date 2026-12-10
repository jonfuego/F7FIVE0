"""Synthetic upgrade coverage. No live library, service or database required."""
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

import pytest
from sqlalchemy import select

from app import scheduler
from app.config import settings
from app.models.art import ArtOverride
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.playback import WatchHistory, WatchProgress
from app.models.tv import Episode, Season, Series
from app.models.user import User
from app.services import app_settings, folder_base_report, library_folders, path_map, scan_status, sync
from app.services.folder_base_report import COUNTS
from tests.test_library_scan import _fake_probe, _touch, authed, file_db, libs  # noqa: F401


def test_first_full_scan_records_pre_mutation_counts_once(file_db, libs, monkeypatch):
    _fake_probe(monkeypatch)
    _touch(libs["movies"] / "New Movie (2000).mkv")
    scheduler._run_folder_scan(["movies"])
    with file_db() as db:
        report = app_settings.get(db, "folder_base_report:movies")
        assert report is not None
        assert report["new"] == 1 and report["matched"] == 0
        assert app_settings.get(db, "folder_base_adopted:movies") == {"adopted": True}
        assert app_settings.get(db, "folder_base_report:tv") is None

    _touch(libs["movies"] / "Second Movie (2001).mkv")
    scheduler._run_folder_scan(["movies"])
    with file_db() as db:
        assert app_settings.get(db, "folder_base_report:movies") == report


def seed_arr_synced_library(db, roots, monkeypatch):
    """2ef3554 sync._upsert_* output: payload IDs, translated paths, ready
    files and source-specific art. The synthetic share maps to tmp_path;
    neither the fixture nor the fake clients contact a real UNC endpoint.
    """
    share = r"\\synthetic.invalid\migration"
    monkeypatch.setattr(settings, "path_rewrite_rules", f"{share}={roots['movies'].parent}")
    monkeypatch.setattr(path_map, "_RULES_CACHE", None)
    if Path("/").anchor == "/":
        # Production path mapping emits Windows separators. Use a local mount
        # spelling for this one fixture mapping on Linux CI.
        original = path_map.apply_rule

        def local_mount(path, src, dst):
            mapped = original(path, src, dst)
            return mapped.replace("\\", "/") if mapped is not None and src == share else mapped

        monkeypatch.setattr(path_map, "apply_rule", local_mount)
    library_folders.ensure_seeded(db)
    movie = Movie(title="Versions", year=2001, radarr_id=101, tmdb_id=501)
    fileless = Movie(title="Adoption", year=2002, radarr_id=102, tmdb_id=502)
    # A scan-created owner beside a previously file-less *arr row.
    scan_movie = Movie(title="Adoption", year=2002)
    series = Series(title="Numbered", sonarr_id=201, tvdb_id=601)
    artist = Artist(name="Synthetic Artist", lidarr_id=301, mbid="aaaaaaaa-0000-4000-8000-000000000001")
    user = User(username="fixture", display_name="Fixture", password_hash="!", role="member", is_active=False)
    db.add_all([movie, fileless, scan_movie, series, artist, user])
    db.flush()
    parsed = Episode(series_id=series.id, season_number=1, episode_number=1)
    unparsed = Episode(series_id=series.id, season_number=1, episode_number=2)
    album = Album(artist_id=artist.id, title="Synthetic Album", mbid="aaaaaaaa-0000-4000-8000-000000000002")
    db.add_all([parsed, unparsed, Season(series_id=series.id, season_number=1), album])
    db.flush()
    track = Track(album_id=album.id, title="Synthetic Track", track_number=1,
                  mbid="aaaaaaaa-0000-4000-8000-000000000003")
    db.add(track)
    db.flush()
    ids, payload_paths = {}, {}

    def ready(name, kind, ref, path, size=16, exists=True):
        if exists:
            _touch(path, size)
        reported = share + "\\" + str(PureWindowsPath(path.relative_to(roots["movies"].parent)))
        stored = path_map.translate(reported, db)
        assert stored == str(path)
        row = MediaFile(kind=kind, ref_id=ref.id, path=stored, scan_state=ScanState.ready,
                        size_bytes=size, probed_at=datetime.now(timezone.utc),
                        library_id=library_folders.library_for_path(db, stored))
        db.add(row)
        db.flush()
        ids[name], payload_paths[name] = row.id, reported
        return row

    ready("main", MediaKind.movie, movie, roots["movies"] / "Versions (2001)" / "Main.mkv", 32)
    ready("version", MediaKind.movie, movie, roots["movies"] / "Versions (2001)" / "Alternate.mkv")
    fold_file = ready("fold", MediaKind.movie, scan_movie,
                      roots["movies"] / "Adoption (2002) {tmdb-502}" / "Adoption.mkv")
    ready("absent", MediaKind.movie, movie, roots["movies"] / "Gone.mkv", exists=False)
    ready("parsed", MediaKind.episode, parsed, roots["tv"] / "Numbered" / "Numbered S01E01.mkv")
    ready("unparsed", MediaKind.episode, unparsed, roots["tv"] / "Numbered" / "Numbered - 123.mkv")
    ready("track", MediaKind.track, track, roots["music"] / artist.name / album.title / "01 Synthetic Track.flac")
    _touch(roots["movies"] / "Brand New (2003).mkv")
    db.add(WatchHistory(user_id=user.id, media_file_id=fold_file.id, ref_kind="movie", ref_id=scan_movie.id,
                        started_at=datetime.now(timezone.utc), last_position_sec=42))
    for name, position in [("main", 21), ("fold", 42)]:
        db.add(WatchProgress(user_id=user.id, media_file_id=ids[name], position_sec=position))
    db.add_all(ArtOverride(entity_kind=kind, entity_id=id_, role="poster", set_by=user.id,
                           local_path=f"{kind}/fixture.jpg", source_kind=source)
               for kind, id_, source in [("movie", fileless.id, "radarr"), ("series", series.id, "sonarr"),
                                         ("artist", artist.id, "lidarr")])
    db.commit()
    return ids, payload_paths, fileless.id, scan_movie.id


def test_migration_of_arr_synced_library(file_db, libs, monkeypatch):
    with file_db() as db:
        ids, paths, winner, loser = seed_arr_synced_library(db, libs, monkeypatch)

    class FakeArr:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def probe(self, timeout): return None
        def list_movies(self):
            return [{"id": 101, "tmdbId": 501, "title": "Versions", "year": 2001, "hasFile": False},
                    {"id": 102, "tmdbId": 502, "title": "Adoption", "year": 2002,
                     "hasFile": True, "movieFile": {"path": paths["fold"]}}]
        def list_series(self):
            return [{"id": 201, "tvdbId": 601, "title": "Numbered", "overview": "Sonarr details"}]
        def list_episodes(self, _):
            return [{"seasonNumber": 1, "episodeNumber": 2, "title": "Episode two", "hasFile": True,
                     "episodeFileId": 12}]
        def list_episode_files(self, _):
            return [{"id": 12, "path": paths["unparsed"]}]
        def list_artists(self):
            return [{"id": 301, "foreignArtistId": "aaaaaaaa-0000-4000-8000-000000000001",
                     "artistName": "Synthetic Artist", "overview": "Lidarr details"}]
        def list_track_files(self, _):
            return [{"id": 13, "path": paths["track"]}]
        def list_albums(self, _):
            return [{"id": 302, "foreignAlbumId": "aaaaaaaa-0000-4000-8000-000000000002",
                     "title": "Synthetic Album"}]
        def list_tracks(self, _):
            return [{"foreignTrackId": "aaaaaaaa-0000-4000-8000-000000000003", "trackNumber": "1",
                     "title": "Synthetic Track", "hasFile": True, "trackFileId": 13}]

    for app in ("Radarr", "Sonarr", "Lidarr"):
        monkeypatch.setattr(settings, f"{app.lower()}_api_key", "fixture")
        monkeypatch.setattr(sync, f"{app}Client", FakeArr)
    probes = _fake_probe(monkeypatch)
    scheduler._run_folder_scan(["movies", "tv", "music"])
    with file_db() as db:
        for name in ids:
            expected = ScanState.missing if name == "absent" else ScanState.ready
            assert db.get(MediaFile, ids[name]).scan_state == expected, name
        reports = {kind: app_settings.get(db, f"folder_base_report:{kind}") for kind in libs}
        assert all(report is not None for report in reports.values())
        assert {kind: tuple(report[k] for k in COUNTS) for kind, report in reports.items()} == {
            "movies": (2, 1, 1, 1, 1, 0), "tv": (1, 1, 0, 0, 0, 0), "music": (1, 0, 0, 0, 0, 0),
        }
        assert db.get(Movie, loser) is None
        assert db.get(MediaFile, ids["fold"]).ref_id == winner
        history = db.scalar(select(WatchHistory))
        assert (history.media_file_id, history.ref_id, history.last_position_sec) == (ids["fold"], winner, 42)
        assert {p.media_file_id: p.position_sec for p in db.scalars(select(WatchProgress))} == {
            ids["main"]: 21, ids["fold"]: 42,
        }
        assert set(db.scalars(select(ArtOverride.source_kind))) == {"radarr", "sonarr", "lidarr"}
        assert all(app_settings.get(db, f"folder_base_adopted:{kind}") for kind in libs)
        assert {app: result["state"] for app, result in scan_status.arr_read(db)["apps"].items()} == {
            "radarr": "done", "sonarr": "done", "lidarr": "done",
        }
        assert db.get(Episode, db.get(MediaFile, ids["unparsed"]).ref_id).title == "Episode two"
        files = set(db.scalars(select(MediaFile.id)))
        movies = set(db.scalars(select(Movie.id)))
    assert probes == [str(libs["movies"] / "Brand New (2003).mkv")]
    scheduler._run_folder_scan(["movies", "tv", "music"])
    with file_db() as db:
        assert {kind: app_settings.get(db, f"folder_base_report:{kind}") for kind in libs} == reports
        assert set(db.scalars(select(MediaFile.id))) == files
        assert set(db.scalars(select(Movie.id))) == movies


def test_migration_report_does_not_release_the_empty_root_brake(file_db, libs, monkeypatch):
    with file_db() as db:
        ids, _, _, _ = seed_arr_synced_library(db, libs, monkeypatch)
    tv = libs["tv"]
    saved = tv.rename(tv.with_name("synthetic-tv-unmounted"))
    tv.mkdir()
    for _ in range(2):
        scheduler._run_folder_scan(["tv"])
        with file_db() as db:
            report = app_settings.get(db, "folder_base_report:tv")
            assert report is not None
            assert (report["matched"], report["missing"]) == (0, 2)
            assert app_settings.get(db, "folder_base_adopted:tv") == {"adopted": True}
            assert scan_status.read(db)["libraries"]["tv"]["warnings"] == [
                f"Found 0 of 2 known files under {tv}; not marking the rest missing. Check the folder is mounted."
            ]
            assert all(db.get(MediaFile, ids[name]).scan_state == ScanState.ready for name in ("parsed", "unparsed"))
    tv.rmdir()
    saved.rename(tv)
    scheduler._run_folder_scan(["tv"])
    with file_db() as db:
        assert scan_status.read(db)["libraries"]["tv"]["warnings"] == []
        assert app_settings.get(db, "folder_base_report:tv") == report


@pytest.mark.parametrize("conflicting_id", [None, 202])
def test_report_finds_series_candidate_from_tag_and_path_but_refuses_conflicting_ids(
    db_session, libs, conflicting_id,
):
    tagged = libs["tv"] / "Numbered {tmdb-601}" / "Numbered S01E01.mkv"
    _touch(tagged)
    linked = Series(title="Numbered", sonarr_id=201, tmdb_id=601)
    owner = Series(title="Numbered", sonarr_id=conflicting_id)
    db_session.add_all([linked, owner])
    db_session.flush()
    episode = Episode(series_id=owner.id, season_number=1, episode_number=1)
    db_session.add(episode)
    db_session.flush()
    db_session.add(MediaFile(kind=MediaKind.episode, ref_id=episode.id, path=str(tagged), scan_state=ScanState.ready))
    db_session.flush()
    report = folder_base_report.build(db_session, "tv")
    assert report["matched"] == 1
    assert report["duplicates"] == (1 if conflicting_id is None else 0)
    if not conflicting_id:
        assert report["samples"]["duplicates"] == [
            {"path": str(tagged), "entity": "series", "row_ids": sorted([str(linked.id), str(owner.id)])},
        ]
    assert db_session.get(Series, linked.id) is linked and db_session.get(Series, owner.id) is owner


def test_admin_scan_exposes_counts_without_sample_paths(authed, db_session):
    client, admin, member = authed
    summary = {"matched": 2, "kept": 1, "missing": 0, "new": 0, "duplicates": 1, "unavailable": 0}
    app_settings.put(db_session, "folder_base_report:movies", {**summary, "samples": {"kept": ["private"]}})
    assert client.get("/api/admin/library/scan", headers=member).status_code == 403
    assert client.get("/api/admin/library/scan", headers=admin).json()["first_pass_reports"] == {"movies": summary}


def test_preflight_does_not_call_an_unlinked_skipped_file_kept(db_session, libs):
    movie = Movie(title="Unlinked")
    db_session.add(movie)
    db_session.flush()
    path = libs["movies"] / "Unlinked" / "sample.mkv"
    _touch(path)
    db_session.add(MediaFile(kind=MediaKind.movie, ref_id=movie.id, path=str(path), scan_state=ScanState.ready))
    db_session.flush()
    report = folder_base_report.build(db_session, "movies")
    assert (report["kept"], report["missing"], report["unparsed"]) == (0, 0, 1)


def test_cli_prints_live_inventory_without_persisting_it(file_db, libs, monkeypatch, capsys):
    import json
    from app import cli
    from app import db as database

    monkeypatch.setattr(database, "SessionLocal", file_db)
    for index in range(23):
        _touch(libs["movies"] / f"Preview {index:02} (2000).mkv")
    assert cli.main(["folder-base-report", "--kind", "movies"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert set(output) == {"movies"}
    assert output["movies"]["new"] == 23
    assert output["movies"]["samples"]["new"] == [
        str(libs["movies"] / f"Preview {index:02} (2000).mkv") for index in range(20)
    ]
    with file_db() as db:
        assert app_settings.get(db, "folder_base_report:movies") is None
        assert db.scalar(select(MediaFile)) is None