"""Commands: authority, dedupe, clamps, the rev counter under concurrency, and the
two room locks (spec 3.3, 3.2; Range A acceptance 2)."""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from app.models.room import WatchRoom
from app.models.user import User
from app.services import room_limits, rooms
from app.services.room_limits import RateLimited

from tests.rooms_support import (
    drain, enable_rooms, mk_movie_file, mk_user, open_stream, threaded_sessions, types,  # noqa: F401
)


@pytest.fixture()
def room(db_session):
    db = db_session
    enable_rooms(db)
    r = type("R", (), {})()
    r.db = db
    r.host, r.b, r.c = mk_user(db, "host"), mk_user(db, "bee"), mk_user(db, "cee")
    r.movie = mk_movie_file(db, duration_sec=600)
    snap = rooms.create_room(db, r.host, r.movie.id)
    r.id = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, r.host, r.id, [r.b.id, r.c.id])
    rooms.join_room(db, r.b, r.id)
    rooms.join_room(db, r.c, r.id)
    return r


def cmd(r, user, ctype, pos=None, cmd_id=None):
    return rooms.apply_command(r.db, user, r.id, cmd_id or str(uuid.uuid4()), ctype, pos)


def test_only_a_controller_may_command(room):
    with pytest.raises(rooms.RoomError) as e:
        cmd(room, room.b, "play")
    assert (e.value.status, e.value.code) == (403, "no_control")
    rooms.set_member_control(room.db, room.host, room.id, room.b.id, True)
    assert cmd(room, room.b, "play")["state"]["playing"] is True
    with pytest.raises(rooms.RoomError):
        cmd(room, room.c, "pause")
    rooms.patch_room(room.db, room.host, room.id, everyone_controls=True)
    assert cmd(room, room.c, "pause")["state"]["playing"] is False
    rooms.patch_room(room.db, room.host, room.id, everyone_controls=False)
    rooms.set_member_control(room.db, room.host, room.id, room.b.id, False)
    with pytest.raises(rooms.RoomError):
        cmd(room, room.b, "play")


def test_a_non_member_gets_404_not_403(room):
    outsider = mk_user(room.db, "out")
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(room.db, outsider, room.id, str(uuid.uuid4()), "play")
    assert e.value.status == 404


def test_play_pause_seek_follow_the_clock_and_bump_rev_by_one(room, monkeypatch):
    t = [1_000_000]
    monkeypatch.setattr(rooms, "clock_ms", lambda: t[0])
    s = cmd(room, room.host, "play")["state"]
    assert (s["rev"], s["playing"], s["anchor_server_ms"]) == (1, True, 1_001_200)
    t[0] += 11_200                                        # 10 s into playback
    s = cmd(room, room.host, "pause")["state"]
    assert (s["rev"], s["playing"], s["anchor_pos_ms"]) == (2, False, 10_000)
    s = cmd(room, room.host, "seek", 90_000)["state"]
    assert (s["rev"], s["anchor_pos_ms"], s["anchor_server_ms"]) == (3, 90_000, t[0])
    s = cmd(room, room.host, "seek", 10**9)["state"]
    assert s["anchor_pos_ms"] == 600_000                  # clamped to duration_ms
    with pytest.raises(rooms.RoomError) as e:
        cmd(room, room.host, "seek")
    assert (e.value.status, e.value.code) == (422, "pos_ms_required")


def test_play_while_playing_and_pause_while_paused_change_nothing(room):
    cmd(room, room.host, "play")
    before = cmd(room, room.host, "play")["state"]["rev"]
    assert before == 1
    cmd(room, room.host, "pause")
    assert cmd(room, room.host, "pause")["state"]["rev"] == 2


def test_duplicate_cmd_id_from_the_same_user_bumps_once_from_another_user_again(room):
    rooms.patch_room(room.db, room.host, room.id, everyone_controls=True)
    cid = str(uuid.uuid4())
    first = cmd(room, room.host, "seek", 5_000, cid)
    again = cmd(room, room.host, "seek", 99_000, cid)       # a retry: same answer, not re-applied
    assert again == first and again["state"]["rev"] == 1 and again["state"]["anchor_pos_ms"] == 5_000
    other = cmd(room, room.b, "seek", 7_000, cid)             # another user's id slot is their own
    assert other["state"]["rev"] == 2 and other["state"]["anchor_pos_ms"] == 7_000


def test_cmd_id_memory_keeps_the_last_64(room):
    cids = [str(uuid.uuid4()) for _ in range(70)]
    for i, cid in enumerate(cids):
        room_limits.windows.reset()
        cmd(room, room.host, "seek", i * 1000, cid)
    rev = rooms.get_snapshot(room.db, room.host, room.id)["state"]["rev"]
    room_limits.windows.reset()
    assert cmd(room, room.host, "seek", 1, cids[-1])["state"]["rev"] == rev      # remembered
    room_limits.windows.reset()
    assert cmd(room, room.host, "seek", 1, cids[0])["state"]["rev"] == rev + 1    # forgotten


def test_commands_are_limited_to_ten_per_ten_seconds_per_user_and_room(room):
    for i in range(room_limits.COMMANDS[0]):
        cmd(room, room.host, "seek", i)
    with pytest.raises(RateLimited):
        cmd(room, room.host, "seek", 1)
    assert rooms.get_snapshot(room.db, room.host, room.id)["state"]["rev"] == 10   # nothing changed


def test_room_state_event_goes_to_members_only_with_cmd_and_actor(room):
    sb, _ = open_stream(room.b)
    outsider = mk_user(room.db, "out")
    so, _ = open_stream(outsider)
    cmd(room, room.host, "play")
    ev = [e for e in drain(sb) if e.type == "room.state"]
    assert len(ev) == 1 and ev[0].data["cmd"] == "play"
    assert ev[0].data["by_user_id"] == str(room.host.id) and ev[0].data["rev"] == 1
    assert "server_ms" in ev[0].data
    assert drain(so) == []


def test_the_end_of_the_media_pauses_the_room_at_duration(room, monkeypatch):
    t = [5_000_000]
    monkeypatch.setattr(rooms, "clock_ms", lambda: t[0])
    cmd(room, room.host, "seek", 590_000)
    cmd(room, room.host, "play")
    t[0] += 1_200 + 9_999
    rooms.tick_all(room.db, t[0])
    assert room.db.get(WatchRoom, room.id).playing is True
    t[0] += 2
    rooms.tick_all(room.db, t[0])
    row = room.db.get(WatchRoom, room.id)
    assert row.playing is False and row.anchor_pos_ms == 600_000


# ---- concurrency: the rev counter is gapless ---------------------------------------------
def _build_concurrent_room(factory):
    """Four controllers in one room, rows committed through independent sessions."""
    with factory() as db:
        enable_rooms(db)
        users = [mk_user(db, f"u{i}") for i in range(4)]
        mf = mk_movie_file(db, duration_sec=3600)
        snap = rooms.create_room(db, users[0], mf.id)
        rid = uuid.UUID(snap["room"]["id"])
        rooms.invite(db, users[0], rid, [u.id for u in users[1:]])
        for u in users[1:]:
            rooms.join_room(db, u, rid)
        rooms.patch_room(db, users[0], rid, everyone_controls=True)
        return rid, [u.id for u in users]


def _hammer(factory, rid, user_ids, per_user=5):
    revs, errors = [], []
    start = threading.Barrier(len(user_ids))

    def worker(uid):
        db = factory()
        try:
            user = db.get(User, uid)
            start.wait(10)
            for i in range(per_user):
                try:
                    snap = rooms.apply_command(db, user, rid, str(uuid.uuid4()), "seek",
                                               1000 * (i + 1) + hash(uid) % 997)
                    revs.append(snap["state"]["rev"])
                except Exception as exc:     # a lock failure shows up as an error too
                    errors.append(repr(exc))
                    db.rollback()
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(u,)) for u in user_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
        assert not t.is_alive(), "a worker hung"
    return revs, errors


def _slow_race(room_id):
    time.sleep(0.01)      # widen the gap between reading the row and writing it


def test_rev_is_strictly_increasing_and_gapless_under_concurrent_commands(threaded_sessions, monkeypatch):
    rid, users = _build_concurrent_room(threaded_sessions)
    room_limits.windows.reset()
    monkeypatch.setattr(room_limits, "COMMANDS", (1000, 10.0))
    monkeypatch.setattr(rooms, "_race_hook", _slow_race)
    revs, errors = _hammer(threaded_sessions, rid, users, per_user=5)      # 4 x 5 = 20 commands
    assert errors == []
    assert sorted(revs) == list(range(1, 21))


def test_mutant_without_the_in_process_room_lock_is_caught(threaded_sessions, monkeypatch):
    """Negative control: with the in-process lock off (and, on SQLite, no row lock
    to fall back on) the same 20 commands lose updates or fail."""
    if threaded_sessions.kw["bind"].dialect.name == "postgresql":
        pytest.skip("on PostgreSQL FOR UPDATE alone keeps the counter; see the PG-only test")
    rid, users = _build_concurrent_room(threaded_sessions)
    room_limits.windows.reset()
    monkeypatch.setattr(room_limits, "COMMANDS", (1000, 10.0))
    monkeypatch.setattr(rooms, "_race_hook", _slow_race)
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", False)
    revs, errors = _hammer(threaded_sessions, rid, users, per_user=5)
    assert errors or sorted(revs) != list(range(1, 21))


def test_postgres_for_update_alone_orders_commands(threaded_sessions, monkeypatch):
    """PostgreSQL only: the in-process lock is off, so `SELECT ... FOR UPDATE`
    carries the whole ordering. With FOR UPDATE off too the counter breaks."""
    if threaded_sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL (the row lock is a no-op on SQLite)")
    rid, users = _build_concurrent_room(threaded_sessions)
    room_limits.windows.reset()
    monkeypatch.setattr(room_limits, "COMMANDS", (1000, 10.0))
    monkeypatch.setattr(rooms, "_race_hook", _slow_race)
    monkeypatch.setattr(rooms, "USE_INPROCESS_LOCK", False)
    revs, errors = _hammer(threaded_sessions, rid, users, per_user=5)
    assert errors == [] and sorted(revs) == list(range(1, 21))
    # the mutant: no FOR UPDATE either
    rid2, users2 = _build_concurrent_room(threaded_sessions)
    monkeypatch.setattr(rooms, "USE_ROW_LOCK", False)
    revs, errors = _hammer(threaded_sessions, rid2, users2, per_user=5)
    assert errors or sorted(revs) != list(range(1, 21))
