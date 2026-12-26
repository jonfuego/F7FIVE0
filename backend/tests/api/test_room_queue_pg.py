"""Concurrency on the queue (Range E acceptance 1): `queue_rev` is gapless and positions are
unique under 20 simultaneous edits. On PostgreSQL the same runs prove `SELECT ... FOR UPDATE`
alone (the in-process lock switched off by the test seam). The mutant at the bottom switches
BOTH locks off and widens the read-then-write window: it must break the room."""
from __future__ import annotations

import threading
import time
import uuid

import pytest
from sqlalchemy import select

from app.models.room import RoomQueueItem, WatchRoom
from app.models.user import User
from app.services import room_limits, room_queue, rooms

from tests.rooms_support import enable_rooms, mk_track_file, mk_user, threaded_sessions  # noqa: F401

N = 20


def _is_pg(factory) -> bool:
    return factory.kw["bind"].dialect.name == "postgresql"


def _race(fns):
    out, barrier = [None] * len(fns), threading.Barrier(len(fns))

    def run(i, fn):
        barrier.wait(15)
        try:
            out[i] = ("ok", fn())
        except rooms.RoomError as e:
            out[i] = ("err", (e.status, e.code))
        except Exception as e:                       # an unexpected failure is reported, not hidden
            out[i] = ("boom", repr(e))

    ts = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(90)
        assert not t.is_alive()
    return out


def _world(factory):
    with factory() as db:
        enable_rooms(db)
        host = mk_user(db, "host")
        first = mk_track_file(db, title="first")
        extra = [mk_track_file(db, title=f"t{i}") for i in range(N)]
        rid = uuid.UUID(rooms.create_room(db, host, first.id)["room"]["id"])
        return rid, host.id, [f.id for f in extra]


def _add(factory, rid, uid, fid):
    def run():
        with factory() as db:
            return room_queue.add(db, db.get(User, uid), rid, [fid])["queue_rev"]
    return run


def _state(factory, rid):
    with factory() as db:
        room = db.get(WatchRoom, rid)
        positions = db.scalars(select(RoomQueueItem.position).where(
            RoomQueueItem.room_id == rid).order_by(RoomQueueItem.position)).all()
        return room.queue_rev, positions


@pytest.mark.parametrize("inprocess_lock", [True, False])
def test_twenty_concurrent_edits_leave_queue_rev_gapless_and_positions_unique(
        threaded_sessions, monkeypatch, inprocess_lock):
    if not inprocess_lock and not _is_pg(threaded_sessions):
        pytest.skip("with the in-process lock off only PostgreSQL's FOR UPDATE orders the edits")
    rid, uid, files = _world(threaded_sessions)
    room_limits.windows.reset()
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", inprocess_lock)
    results = _race([_add(threaded_sessions, rid, uid, f) for f in files])
    assert [r[0] for r in results] == ["ok"] * N, results
    # every call saw its own revision: 2..N+1 (the room's first item was revision 1)
    assert sorted(r[1] for r in results) == list(range(2, N + 2))
    rev, positions = _state(threaded_sessions, rid)
    assert rev == N + 1 and positions == list(range(N + 1))


def test_concurrent_removes_and_moves_keep_the_queue_consistent(threaded_sessions):
    rid, uid, files = _world(threaded_sessions)
    room_limits.windows.reset()
    with threaded_sessions() as db:
        out = room_queue.add(db, db.get(User, uid), rid, files[:12])
        ids = [uuid.UUID(i["id"]) for i in out["queue"]][1:]

    def remove(item):
        def run():
            with threaded_sessions() as db:
                return room_queue.remove(db, db.get(User, uid), rid, item)["queue_rev"]
        return run

    def move(item, to):
        def run():
            with threaded_sessions() as db:
                try:
                    return room_queue.move(db, db.get(User, uid), rid, item, to)["queue_rev"]
                except rooms.RoomError as e:
                    if e.code == "item_not_found":      # lost the race to a remove: a clean answer
                        return -1
                    raise
        return run

    jobs = [remove(i) for i in ids[:6]] + [move(i, 1) for i in ids[6:]]
    results = _race(jobs)
    assert all(r[0] == "ok" for r in results), results
    rev, positions = _state(threaded_sessions, rid)
    assert len(positions) == 1 + 12 - 6 and len(set(positions)) == len(positions)
    removed = [r[1] for r in results[:6]]
    assert len(set(removed)) == 6                                # no revision issued twice
    assert 2 + 6 <= rev <= 2 + 12 and max(removed) <= rev        # six removes, plus the moves that changed order


def test_mutant_without_either_lock_breaks_the_room_under_the_same_race(threaded_sessions, monkeypatch):
    """The read-then-write the locks exist to prevent: widen the window between reading the
    next position and inserting, drop both locks, and the 20 adds collide."""
    rid, uid, files = _world(threaded_sessions)
    room_limits.windows.reset()
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", False)
    monkeypatch.setattr(rooms, "USE_ROW_LOCK", False)
    monkeypatch.setattr(rooms, "_race_hook", lambda room_id: time.sleep(0.15))
    results = _race([_add(threaded_sessions, rid, uid, f) for f in files])
    clean = ([r[0] for r in results] == ["ok"] * N
             and sorted(r[1] for r in results) == list(range(2, N + 2)))
    assert not clean, "the unlocked mutant behaved like the real thing: the race is not being exercised"
