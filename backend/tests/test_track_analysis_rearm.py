"""T13: fold commits wake the idle job, and only music passes re-arm at the tail."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app import db as app_db, scheduler
from app.db import Base
from app.models.audio_analysis import ANALYSIS_VERSION, TrackAudioAnalysis
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.music import Album, Artist, Track
from app.services import audio_analysis, sync


class AudioJobs:
    def __init__(self):
        self.jobs = []

    def add_job(self, fn, *, id, next_run_time, **_):
        if id == scheduler.JOB_AUDIO_ANALYSIS:
            assert next_run_time is not None
            self.jobs.append(fn)


@pytest.fixture
def sessions(engine, tmp_path, monkeypatch):
    # The shared in-memory fixture uses a single connection; it cannot prove
    # a reader sees only committed state. Use a private on-disk SQLite engine.
    if engine.dialect.name == "postgresql":
        # The PostgreSQL run: a second pool on the suite's database does the same job.
        from tests.conftest import private_pg_engine, wipe_all_tables

        db = private_pg_engine(engine)
        factory = sessionmaker(bind=db, autoflush=False, expire_on_commit=False)
        monkeypatch.setattr(scheduler, "SessionLocal", factory)
        monkeypatch.setattr(app_db, "SessionLocal", factory)
        yield factory
        db.dispose()
        wipe_all_tables(engine)
        return

    db = create_engine(f"sqlite:///{(tmp_path / 'fold.sqlite').as_posix()}")

    @event.listens_for(db, "connect")
    def configure(connection, _record):
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(db, "begin")
    def begin(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(db)
    factory = sessionmaker(bind=db, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    yield factory
    db.dispose()


@pytest.fixture
def audio_jobs(monkeypatch):
    queue = AudioJobs()
    monkeypatch.setattr(scheduler, "_scheduler", queue)
    monkeypatch.setattr(scheduler.live_hub, "publish", lambda *args: None)
    monkeypatch.setattr(sync, "schedule_pending_enrichment", lambda *args: None)
    return queue.jobs


@pytest.mark.parametrize("boundary", ["periodic", "finish", "rollback"])
def test_music_details_rearms_at_fold_commit_and_the_idle_job_analyzes_the_track(
    sessions, audio_jobs, tmp_path, monkeypatch, boundary,
):
    monkeypatch.setattr(sync.arr_settings, "configured", lambda app: app == "lidarr")
    monkeypatch.setattr(sync, "BATCH_SIZE", 1 if boundary == "periodic" else 25)
    path = tmp_path / "synthetic.flac"
    path.write_bytes(b"not real audio")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with sessions() as db:
        for name, provider_id in [("Example", 5), ("Example ", None)]:
            artist = Artist(name=name, lidarr_id=provider_id)
            db.add(artist)
            db.flush()
            album = Album(artist_id=artist.id, title="Album")
            db.add(album)
            db.flush()
            track = Track(album_id=album.id, title="Track", disc_number=1, track_number=1)
            db.add(track)
            db.flush()
            row = TrackAudioAnalysis(track_id=track.id, analysis_version=ANALYSIS_VERSION - 1, analyzed_at=now)
            if provider_id is not None:
                sid = track.id
            else:
                lid = track.id
                media = MediaFile(kind=MediaKind.track, ref_id=lid, path=str(path), scan_state=ScanState.ready)
                db.add(media)
                db.flush()
                row.media_file_id = fid = media.id
            db.add(row)
        db.commit()
        assert audio_analysis.tracks_needing_analysis(db) == []
    assert audio_jobs == []

    class Lidarr:
        def list_track_files(self, _):
            return [{"id": 1, "path": str(path)}]

        def list_albums(self, _):
            return []

    def after_fold():
        with sessions() as reader:
            assert reader.get(Track, lid) is None
            row = reader.scalar(select(TrackAudioAnalysis).where(TrackAudioAnalysis.track_id == sid))
            assert row and row.analyzed_at is None and row.media_file_id == fid

    def run_lidarr(db, stats):
        sync._sync_one_artist(db, Lidarr(), {"id": 5, "artistName": "Example"}, stats, throttle=False)
        if boundary == "rollback":
            raise RuntimeError("synthetic failure before commit")
        assert audio_jobs == []  # A released savepoint is not a commit.
        sync._tick(stats)
        if boundary == "periodic":
            assert len(audio_jobs) == 1
            after_fold()

    def check_before_tail(*_):
        if boundary == "rollback":
            assert audio_jobs == []
            with sessions() as reader:
                assert reader.get(Track, lid) is not None
        else:
            assert len(audio_jobs) == 1
            after_fold()

    # run_pass catches exceptions from its body. Verify the observations again
    # outside it so an assertion in a test double cannot be swallowed.
    tail_reached = []

    def tail(*args):
        check_before_tail(*args)
        tail_reached.append(True)

    monkeypatch.setattr(sync, "_run_lidarr", run_lidarr)
    monkeypatch.setattr(scheduler.live_hub, "publish", tail)
    measurements = []

    def measure(media_path):
        measurements.append(media_path)
        return -14.0

    monkeypatch.setattr(audio_analysis, "measure_loudness", measure)
    monkeypatch.setattr(audio_analysis, "compute_waveform", lambda _: [5, 10])

    assert scheduler.run_pass(scheduler._Batch(None, {"music": "details"}, set())) == "done"
    assert tail_reached == [True]
    assert len(audio_jobs) == (1 if boundary == "rollback" else 2)
    assert measurements == []
    audio_jobs[0]()  # Execute the captured scheduled job, not the analyzer directly.
    assert measurements == ([] if boundary == "rollback" else [str(path)])
    if boundary != "rollback":
        with sessions() as reader:
            row = reader.scalar(select(TrackAudioAnalysis))
            assert row and row.track_id == sid and row.media_file_id == fid
            assert row.analyzed_at is not None and row.analysis_version == ANALYSIS_VERSION


@pytest.mark.parametrize("kind,expected", [("music", 1), ("movies", 0)])
def test_full_pass_tail_rearms_only_music_without_a_fold(kind, expected, audio_jobs, monkeypatch):
    monkeypatch.setattr(sync.arr_settings, "configured", lambda _: False)
    monkeypatch.setattr(scheduler, "_scan_folders", lambda _: False)
    monkeypatch.setattr(scheduler.folder_base_report, "finish", lambda *_: None)
    assert scheduler.run_pass(scheduler._Batch(None, {kind: "full"}, set())) == "done"
    assert len(audio_jobs) == expected