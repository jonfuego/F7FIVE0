"""The audio-analysis job keeps moving past tracks that have no ready file.

After a track fold invalidates an analysis row (`analyzed_at` NULL, the file
gone or not ready), or when a file goes missing, the track still has no stamped
row. The old working set kept it at the head of the queue: every step picked it,
got `no_file`, re-queued itself, and the tracks behind it never ran. These
tests drive the REAL scheduler step and the real queued job (captured from a
fake scheduler, never called by hand) against synthetic libraries on a private
SQLite file. No ffmpeg, no live data, no real scheduler.
"""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app import db as app_db, scheduler
from app.db import Base
from app.models.audio_analysis import ANALYSIS_VERSION, TrackAudioAnalysis
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.music import Album, Artist, Track
from app.services import audio_analysis, media_paths


class OneSlotScheduler:
    """Mirrors `replace_existing=True`: one pending audio job, a second kick replaces it."""

    def __init__(self):
        self.job = None
        self.kicks = 0

    def add_job(self, fn, *, id, next_run_time, **_):
        if id == scheduler.JOB_AUDIO_ANALYSIS:
            assert next_run_time is not None
            self.job = fn
            self.kicks += 1

    def drain(self, limit=12):
        """Run the queued job, and whatever it queues next, until idle or `limit` runs."""
        runs = 0
        while self.job is not None and runs < limit:
            fn, self.job = self.job, None
            fn()
            runs += 1
        return runs


@pytest.fixture
def sessions(engine, tmp_path, monkeypatch):
    # Private on-disk engine so a second session sees only committed state.
    if engine.dialect.name == "postgresql":
        # The PostgreSQL run: a second pool on the suite's database does the same job.
        from tests.conftest import private_pg_engine, wipe_all_tables

        eng = private_pg_engine(engine)
        factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
        monkeypatch.setattr(scheduler, "SessionLocal", factory)
        monkeypatch.setattr(app_db, "SessionLocal", factory)
        yield factory
        eng.dispose()
        wipe_all_tables(engine)
        return

    eng = create_engine(f"sqlite:///{(tmp_path / 'queue.sqlite').as_posix()}")

    @event.listens_for(eng, "connect")
    def configure(connection, _record):
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(eng, "begin")
    def begin(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    yield factory
    eng.dispose()


@pytest.fixture
def queue(monkeypatch):
    q = OneSlotScheduler()
    monkeypatch.setattr(scheduler, "_scheduler", q)
    return q


@pytest.fixture
def measured(monkeypatch):
    paths = []

    def loud(path, timeout=120.0):
        paths.append(path)
        return -14.0

    monkeypatch.setattr(audio_analysis, "measure_loudness", loud)
    monkeypatch.setattr(audio_analysis, "compute_waveform", lambda *_a, **_k: [10, 50, 90])
    return paths


class Library:
    """Synthetic tracks with explicit ids so the queue order is known."""

    def __init__(self, sessions, tmp_path):
        self.sessions, self.tmp_path = sessions, tmp_path
        with sessions() as db:
            artist = Artist(name="Synthetic")
            db.add(artist)
            db.flush()
            album = Album(artist_id=artist.id, title="Album")
            db.add(album)
            db.commit()
            self.album_id = album.id

    def tid(self, n):
        return uuid.UUID(int=n)

    def path(self, n):
        return self.tmp_path / f"t{n}.flac"

    def track(self, n, state=None, *, stale_row=False):
        """Track n, with one file in `state` (None = no media row at all)."""
        with self.sessions() as db:
            db.add(Track(id=self.tid(n), album_id=self.album_id, title=f"T{n}", track_number=n))
            db.flush()
            fid = None
            if state is not None:
                self.path(n).write_bytes(b"not real audio")
                mf = MediaFile(kind=MediaKind.track, ref_id=self.tid(n), path=str(self.path(n)),
                               scan_state=state)
                db.add(mf)
                db.flush()
                fid = mf.id
            if stale_row:
                # What a track fold leaves behind when the survivor has no ready file.
                db.add(TrackAudioAnalysis(track_id=self.tid(n), media_file_id=None,
                                          analysis_version=ANALYSIS_VERSION, analyzed_at=None))
            db.commit()
            return fid

    def make_ready(self, n):
        with self.sessions() as db:
            mf = db.scalar(select(MediaFile).where(MediaFile.ref_id == self.tid(n)))
            if mf is None:
                self.path(n).write_bytes(b"not real audio")
                db.add(MediaFile(kind=MediaKind.track, ref_id=self.tid(n),
                                 path=str(self.path(n)), scan_state=ScanState.ready))
            else:
                mf.scan_state = ScanState.ready
            db.commit()

    def stamped(self):
        with self.sessions() as db:
            return {r.track_id for r in db.scalars(select(TrackAudioAnalysis))
                    if r.analyzed_at is not None}

    def needing(self):
        with self.sessions() as db:
            return audio_analysis.tracks_needing_analysis(db)


@pytest.fixture
def lib(sessions, tmp_path):
    return Library(sessions, tmp_path)


# Each kind of blocker sorts BEFORE the analyzable tracks (ids 1 and 2 < 10, 11).
BLOCKERS = {
    "no_media_rows": dict(state=None),
    "file_missing": dict(state=ScanState.missing),
    "stale_row_after_fold": dict(state=None, stale_row=True),
    "stale_row_file_missing": dict(state=ScanState.missing, stale_row=True),
}


def _blockers(lib):
    for n, spec in zip((1, 2), list(BLOCKERS.values())[:2]):
        lib.track(n, **spec)


@pytest.mark.parametrize("kind", list(BLOCKERS))
def test_queue_moves_past_a_track_with_no_ready_file(kind, lib, queue, measured):
    lib.track(1, **BLOCKERS[kind])
    lib.track(2, **BLOCKERS[kind])
    lib.track(10, ScanState.ready)
    lib.track(11, ScanState.ready)

    scheduler._kick_audio_analysis()
    runs = queue.drain()

    # Both ready tracks were analyzed, once each, and the walk then stopped.
    assert lib.stamped() == {lib.tid(10), lib.tid(11)}
    assert measured == [str(lib.path(10)), str(lib.path(11))]
    assert queue.job is None, "the job must go idle, not re-queue itself forever"
    assert runs <= 3  # two analyses plus one idle check


def test_idle_when_only_tracks_without_a_ready_file_remain(lib, queue, measured):
    _blockers(lib)
    scheduler._kick_audio_analysis()
    queue.kicks = 0
    runs = queue.drain()
    assert runs == 1 and queue.kicks == 0 and queue.job is None
    assert measured == []
    assert lib.stamped() == set()


def test_idle_when_everything_is_analyzed(lib, queue, measured):
    lib.track(10, ScanState.ready)
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(10)}
    assert queue.job is None
    scheduler._kick_audio_analysis()
    queue.kicks = 0
    assert queue.drain() == 1 and queue.kicks == 0  # nothing to do, no re-queue


def test_track_stays_eligible_and_runs_when_its_file_becomes_ready(lib, queue, measured):
    lib.track(1, ScanState.missing, stale_row=True)
    lib.track(2, None)
    lib.track(10, ScanState.ready)
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(10)}
    assert lib.needing() == []  # nothing eligible while the others have no ready file

    # A later scan finds the files; the music pass tail re-arms the idle job.
    lib.make_ready(1)
    lib.make_ready(2)
    assert lib.needing() == [lib.tid(1), lib.tid(2)]  # never dropped, ordered by id
    scheduler._kick_audio_analysis()
    queue.drain()

    assert lib.stamped() == {lib.tid(1), lib.tid(2), lib.tid(10)}
    with lib.sessions() as db:
        row = db.scalar(select(TrackAudioAnalysis).where(TrackAudioAnalysis.track_id == lib.tid(1)))
        assert row.media_file_id is not None and row.analyzed_at is not None
        assert row.analysis_version == ANALYSIS_VERSION
    assert queue.job is None


def test_working_set_needs_one_ready_version_among_several(lib):
    lib.track(1, ScanState.missing)
    with lib.sessions() as db:
        db.add(MediaFile(kind=MediaKind.track, ref_id=lib.tid(1),
                         path=str(lib.tmp_path / "t1-alt.flac"), scan_state=ScanState.ready))
        db.commit()
    lib.track(2, ScanState.missing)
    assert lib.needing() == [lib.tid(1)]


def test_unreadable_path_does_not_stall_the_queue_and_is_not_dropped(lib, queue, measured,
                                                                     monkeypatch):
    # A ready file outside the library roots: analyze_track reports no_file for it.
    lib.track(1, ScanState.ready)
    lib.track(10, ScanState.ready)
    blocked = {str(lib.path(1))}
    real = media_paths.resolve_contained_media_path

    def contained(db, mf):
        if str(getattr(mf, "path", mf)) in blocked:
            raise HTTPException(status_code=403, detail="path_outside_library_roots")
        return real(db, mf)

    monkeypatch.setattr(media_paths, "resolve_contained_media_path", contained)
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(10)}
    assert measured == [str(lib.path(10))]
    assert queue.job is None
    assert lib.needing() == [lib.tid(1)]  # still eligible for a later pass

    blocked.clear()  # the root is fixed; the next re-arm picks it up
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(1), lib.tid(10)}


def test_failed_step_rolls_back_the_track_and_leaves_it_eligible(lib, queue, monkeypatch):
    # Control for commit/rollback: an error mid-analysis stamps nothing, queues nothing,
    # and the next re-arm retries the same track.
    lib.track(10, ScanState.ready)

    def boom(*_a, **_k):
        raise RuntimeError("synthetic ffmpeg crash")

    monkeypatch.setattr(audio_analysis, "measure_loudness", boom)
    monkeypatch.setattr(audio_analysis, "compute_waveform", lambda *_a, **_k: [1])
    scheduler._kick_audio_analysis()
    queue.kicks = 0
    assert queue.drain() == 1 and queue.kicks == 0
    assert lib.stamped() == set()
    with lib.sessions() as db:
        assert db.scalar(select(TrackAudioAnalysis)) is None  # no half-written row survived
    assert lib.needing() == [lib.tid(10)]

    monkeypatch.setattr(audio_analysis, "measure_loudness", lambda *_a, **_k: -14.0)
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(10)}


def test_analysis_commits_before_the_similarity_pass(lib, queue, measured, monkeypatch):
    # The step commits the analyzed row before gains and similarity; a failure in
    # the later stages must not undo it (unchanged behaviour).
    lib.track(10, ScanState.ready)

    def boom(*_a, **_k):
        raise RuntimeError("synthetic similarity failure")

    monkeypatch.setattr(audio_analysis, "rebuild_similarity", boom)
    scheduler._kick_audio_analysis()
    queue.drain()
    assert lib.stamped() == {lib.tid(10)}


def test_progress_total_counts_every_track(lib):
    # Documented, unchanged: `analysis_progress` totals every track, including
    # those waiting for a ready file.
    lib.track(1, None)
    lib.track(10, ScanState.ready)
    with lib.sessions() as db:
        assert audio_analysis.analysis_progress(db) == {"analyzed": 0, "total": 2}

