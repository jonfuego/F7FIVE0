"""Chat order under concurrency (spec 4 and 7, Range D acceptance): 50 senders at once
get unique, contiguous `seq` values 1..50.

The proof that matters runs on PostgreSQL with BOTH room locks switched off
(`USE_INPROCESS_LOCK`, `USE_ROW_LOCK`), so only the atomic
`UPDATE ... RETURNING` in `room_chat._next_seq` orders the inserts. SQLite
serialises writers and proves nothing here; the SQLite run is a smoke test with
the locks on. The negative control swaps `_next_seq` for a read-then-write
version and must lose seqs on PostgreSQL.
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select, update

from app.models.room import RoomMember, RoomMessage, WatchRoom
from app.models.user import User
from app.services import room_chat, rooms

from tests.rooms_support import enable_rooms, mk_movie_file, mk_user, threaded_sessions  # noqa: F401

SENDERS = 50


def _is_pg(factory) -> bool:
    return factory.kw["bind"].dialect.name == "postgresql"


def _world(factory):
    """A room with 50 joined members. Members are written directly: the product caps a
    room at 12, which is not what this test is about."""
    with factory() as db:
        enable_rooms(db)
        host = mk_user(db, "host")
        mf = mk_movie_file(db)
        rid = uuid.UUID(rooms.create_room(db, host, mf.id)["room"]["id"])
        ids = [host.id]
        now = datetime.now(timezone.utc)
        for _ in range(SENDERS - 1):
            u = mk_user(db)
            db.add(RoomMember(room_id=rid, user_id=u.id, status="joined", joined_at=now))
            ids.append(u.id)
        db.commit()
        return rid, ids


def _send_all(factory, rid, ids):
    barrier = threading.Barrier(len(ids))
    out = [None] * len(ids)

    def run(i, uid):
        barrier.wait(30)
        try:
            with factory() as db:
                out[i] = ("ok", room_chat.send_message(db, db.get(User, uid), rid, f"hello {i}")["seq"])
        except Exception as e:                                   # every failure is reported
            out[i] = ("err", repr(e)[:200])

    ts = [threading.Thread(target=run, args=(i, u)) for i, u in enumerate(ids)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
        assert not t.is_alive()
    return out


def _stored(factory, rid):
    with factory() as db:
        seqs = db.scalars(select(RoomMessage.seq).where(RoomMessage.room_id == rid)
                          .order_by(RoomMessage.seq)).all()
        last = db.scalar(select(WatchRoom.last_msg_seq).where(WatchRoom.id == rid))
    return list(seqs), last


def _read_then_write(db, room_id):
    """The mutant: read the counter, wait, write back the value read plus one."""
    cur = db.scalar(select(WatchRoom.last_msg_seq).where(WatchRoom.id == room_id))
    time.sleep(0.02)
    db.execute(update(WatchRoom).where(WatchRoom.id == room_id).values(last_msg_seq=cur + 1)
               .execution_options(synchronize_session=False))
    return cur + 1


@pytest.mark.parametrize("locks", ["on", "off"])
def test_50_concurrent_senders_get_unique_contiguous_seq(threaded_sessions, monkeypatch, locks):
    if locks == "off" and not _is_pg(threaded_sessions):
        pytest.skip("PostgreSQL only: with both room locks off only the atomic UPDATE orders the sends")
    rid, ids = _world(threaded_sessions)
    if locks == "off":
        monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", False)
        monkeypatch.setattr(rooms, "USE_ROW_LOCK", False)
    results = _send_all(threaded_sessions, rid, ids)
    assert [r for r in results if r[0] != "ok"] == []
    got = sorted(r[1] for r in results)
    assert got == list(range(1, SENDERS + 1))
    seqs, last = _stored(threaded_sessions, rid)
    assert seqs == list(range(1, SENDERS + 1)) and last == SENDERS


def test_mutant_read_then_write_seq_loses_order_on_postgresql(threaded_sessions, monkeypatch):
    """Negative control: the same race with a read-then-write counter must fail (a
    duplicate seq hits the unique constraint, or the counter falls behind)."""
    if not _is_pg(threaded_sessions):
        pytest.skip("PostgreSQL only")
    rid, ids = _world(threaded_sessions)
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", False)
    monkeypatch.setattr(rooms, "USE_ROW_LOCK", False)
    monkeypatch.setattr(room_chat, "_next_seq", _read_then_write)
    results = _send_all(threaded_sessions, rid, ids)
    seqs, last = _stored(threaded_sessions, rid)
    broken = (any(r[0] != "ok" for r in results) or seqs != list(range(1, SENDERS + 1))
              or last != SENDERS)
    assert broken, "a read-then-write seq survived 50 concurrent senders"
