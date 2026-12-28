"""Races the partial unique indexes and the row lock must settle (spec 4 and 12;
Range A acceptance 5 and 9). They run on SQLite too (the in-process lock plus the
indexes); on PostgreSQL the same cases prove `FOR UPDATE` and the real indexes."""
from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import select, text

from app.models.room import RoomMember, WatchRoom
from app.models.user import User
from app.services import room_limits, rooms

from tests.rooms_support import enable_rooms, mk_movie_file, mk_user, threaded_sessions  # noqa: F401


def _is_pg(factory) -> bool:
    return factory.kw["bind"].dialect.name == "postgresql"


def _race(fns):
    out, barrier = [None] * len(fns), threading.Barrier(len(fns))

    def run(i, fn):
        barrier.wait(10)
        try:
            out[i] = ("ok", fn())
        except rooms.RoomError as e:
            out[i] = ("err", (e.status, e.code))
        except Exception as e:                       # an unexpected failure is a failure
            out[i] = ("boom", repr(e))

    ts = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
        assert not t.is_alive()
    return out


def _world(factory, seats=2):
    with factory() as db:
        enable_rooms(db)
        host, b, c = mk_user(db, "host"), mk_user(db, "bee"), mk_user(db, "cee")
        mf = mk_movie_file(db)
        snap = rooms.create_room(db, host, mf.id)
        rid = uuid.UUID(snap["room"]["id"])
        db.get(WatchRoom, rid).max_members = seats
        db.commit()
        rooms.invite(db, host, rid, [b.id, c.id])
        return rid, host.id, b.id, c.id, mf.id


@pytest.mark.parametrize("inprocess_lock", [True, False])
def test_two_simultaneous_joins_for_one_seat_exactly_one_wins(threaded_sessions, monkeypatch, inprocess_lock):
    if not inprocess_lock and not _is_pg(threaded_sessions):
        pytest.skip("with the in-process lock off only PostgreSQL's FOR UPDATE orders the joins")
    rid, _host, b, c, _mf = _world(threaded_sessions, seats=2)
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", inprocess_lock)

    def join(uid):
        def run():
            with threaded_sessions() as db:
                return rooms.join_room(db, db.get(User, uid), rid)["room"]["id"]
        return run

    results = _race([join(b), join(c)])
    assert sorted(r[0] for r in results) == ["err", "ok"], results
    assert [r[1] for r in results if r[0] == "err"] == [(409, "room_full")]
    with threaded_sessions() as db:
        joined = db.scalars(select(RoomMember.user_id).where(
            RoomMember.room_id == rid, RoomMember.status == "joined")).all()
        assert len(joined) == 2                                   # host + exactly one invitee


def test_joined_in_another_room_is_409_through_the_partial_index(threaded_sessions, monkeypatch):
    """The pre-check is switched off, so only `uq_room_members_one_joined` can say no."""
    with threaded_sessions() as db:
        enable_rooms(db)
        h1, h2, v = mk_user(db, "h1"), mk_user(db, "h2"), mk_user(db, "viewer")
        mf = mk_movie_file(db)
        r1 = uuid.UUID(rooms.create_room(db, h1, mf.id)["room"]["id"])
        r2 = uuid.UUID(rooms.create_room(db, h2, mf.id)["room"]["id"])
        rooms.invite(db, h1, r1, [v.id])
        rooms.invite(db, h2, r2, [v.id])
        vid = v.id
    monkeypatch.setattr(rooms, "_already_in_a_room", lambda db, uid: False)
    with threaded_sessions() as db:
        rooms.join_room(db, db.get(User, vid), r1)
    with threaded_sessions() as db:
        with pytest.raises(rooms.RoomError) as e:
            rooms.join_room(db, db.get(User, vid), r2)
    assert (e.value.status, e.value.code) == (409, "already_in_room")
    with threaded_sessions() as db:
        assert len(db.scalars(select(RoomMember.id).where(
            RoomMember.user_id == vid, RoomMember.status == "joined")).all()) == 1


def test_one_open_room_per_host_through_the_partial_index(threaded_sessions, monkeypatch):
    """Both pre-checks are off AND the joined-member index is dropped for the test
    (the host's own member row would otherwise collide first), so only
    `uq_watch_rooms_host_open` can say no. The index is recreated afterwards."""
    eng = threaded_sessions.kw["bind"]
    with threaded_sessions() as db:
        enable_rooms(db)
        h = mk_user(db, "host")
        mf = mk_movie_file(db)
        hid, mid = h.id, mf.id
    room_limits.windows.reset()
    monkeypatch.setattr(rooms, "_already_in_a_room", lambda db, uid: False)
    monkeypatch.setattr(rooms, "_hosts_an_open_room", lambda db, uid: False)
    with eng.begin() as conn:
        conn.execute(text("DROP INDEX uq_room_members_one_joined"))

    def create():
        with threaded_sessions() as db:
            return rooms.create_room(db, db.get(User, hid), mid)["room"]["id"]

    try:
        results = _race([create, create])
        assert sorted(r[0] for r in results) == ["err", "ok"], results
        assert [r[1] for r in results if r[0] == "err"][0] == (409, "room_open")
    finally:
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM room_members"))
            conn.execute(text("CREATE UNIQUE INDEX uq_room_members_one_joined ON room_members "
                              "(user_id) WHERE status = 'joined'"))


def test_mutant_without_the_joined_index_lets_a_user_sit_in_two_rooms(threaded_sessions, monkeypatch):
    """Negative control (PostgreSQL): drop `uq_room_members_one_joined` and the same
    scenario puts one user in two rooms. The index is recreated afterwards."""
    if not _is_pg(threaded_sessions):
        pytest.skip("PostgreSQL only: the index is dropped and recreated in the scratch database")
    eng = threaded_sessions.kw["bind"]
    with threaded_sessions() as db:
        enable_rooms(db)
        h1, h2, v = mk_user(db, "h1"), mk_user(db, "h2"), mk_user(db, "viewer")
        mf = mk_movie_file(db)
        r1 = uuid.UUID(rooms.create_room(db, h1, mf.id)["room"]["id"])
        r2 = uuid.UUID(rooms.create_room(db, h2, mf.id)["room"]["id"])
        rooms.invite(db, h1, r1, [v.id])
        rooms.invite(db, h2, r2, [v.id])
        vid = v.id
    monkeypatch.setattr(rooms, "_already_in_a_room", lambda db, uid: False)
    with eng.begin() as conn:
        conn.execute(text("DROP INDEX uq_room_members_one_joined"))
    try:
        with threaded_sessions() as db:
            rooms.join_room(db, db.get(User, vid), r1)
        with threaded_sessions() as db:
            rooms.join_room(db, db.get(User, vid), r2)          # succeeds: the guard is gone
            assert len(db.scalars(select(RoomMember.id).where(
                RoomMember.user_id == vid, RoomMember.status == "joined")).all()) == 2
    finally:
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM room_members"))
            conn.execute(text("CREATE UNIQUE INDEX uq_room_members_one_joined ON room_members "
                              "(user_id) WHERE status = 'joined'"))
