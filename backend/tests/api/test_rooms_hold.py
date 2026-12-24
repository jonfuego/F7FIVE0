"""Holds, the wait-set and per-member budgets through the service (Range A
acceptance 4 and 13). The pure rules are pinned by the shared vectors; these tests
drive the same rules through `report_sync`, the ticker and the events."""
from __future__ import annotations

import uuid

import pytest

from app.models.room import WatchRoom
from app.services import room_limits, rooms
from app.services.room_clock import HOLD_MIN_MS, LEAD_MS

from tests.rooms_support import (
    drain, enable_rooms, mk_episode_files, mk_user, open_stream,
)

T0 = 50_000_000


@pytest.fixture()
def hold_room(db_session, monkeypatch):
    db = db_session
    enable_rooms(db)
    clock = [T0]
    monkeypatch.setattr(rooms, "clock_ms", lambda: clock[0])
    r = type("R", (), {})()
    r.db, r.clock = db, clock
    r.eps = mk_episode_files(db, 3, duration_sec=3600)
    r.host, r.b, r.c = mk_user(db, "host"), mk_user(db, "bee"), mk_user(db, "cee")
    snap = rooms.create_room(db, r.host, r.eps[0].id)
    r.id = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, r.host, r.id, [r.b.id, r.c.id])
    rooms.join_room(db, r.b, r.id)
    rooms.join_room(db, r.c, r.id)
    r.streams, r.cid = {}, {}
    for name, u in (("host", r.host), ("b", r.b), ("c", r.c)):
        r.streams[name], r.cid[name] = open_stream(u)
    r.user = {"host": r.host, "b": r.b, "c": r.c}

    def state():
        return rooms.get_snapshot(db, r.host, r.id)["state"]

    def pos():
        s = state()
        return s["anchor_pos_ms"] + (max(0, r.clock[0] - s["anchor_server_ms"]) if s["playing"] else 0)

    def sync(who, state_in, pos_ms=None, has_player=True, rev=0):
        pos_ms = pos() if pos_ms is None else pos_ms
        return rooms.report_sync(db, r.user[who], r.id, client_id=r.cid[who], state=state_in,
                                 has_player=has_player, pos_ms=pos_ms, rev=rev)

    r.sync, r.state, r.pos = sync, state, pos
    r.cmd = lambda ctype, pos_ms=None: rooms.apply_command(
        db, r.host, r.id, str(uuid.uuid4()), ctype, pos_ms)
    for who in r.streams:
        r.sync(who, "ready", 0)
    r.cmd("play")
    r.clock[0] += LEAD_MS + 4_000                       # four seconds into the film
    for s in r.streams.values():
        drain(s)
    return r


def events(room, who, type_="room.state"):
    return [e for e in drain(room.streams[who]) if e.type == type_]


def test_buffering_creates_a_hold_everyone_hears_and_all_ready_resumes_after_500ms(hold_room):
    r = hold_room
    here = r.pos()
    assert 3_900 <= here <= 4_100
    r.sync("b", "buffering", here - 500)
    st = r.state()
    assert st["playing"] is False and st["hold"]["reason"] == "buffering"
    assert st["anchor_pos_ms"] == here - 500
    for who in ("host", "c"):
        ev = events(r, who)
        assert [e.data["cmd"] for e in ev] == ["hold"]
    r.clock[0] += 300
    r.sync("b", "ready", here - 500)
    assert r.state()["playing"] is False                  # 300 ms in: not yet
    r.clock[0] += 200
    rooms.tick_all(r.db, r.clock[0])
    st = r.state()
    assert st["playing"] is True and st["hold"] is None
    assert st["anchor_server_ms"] == r.clock[0] + LEAD_MS
    assert [e.data["cmd"] for e in events(r, "c")][-1] == "resume"


def test_hold_anchor_is_clamped_to_two_seconds_behind_the_server_position(hold_room):
    r = hold_room
    r.clock[0] = T0 + 4_500                               # 4.5 s after the play: inside the 5 s quiet window
    here = r.pos()
    assert here == 4_500 - LEAD_MS
    r.sync("b", "buffering", 0)                           # reports from far back
    assert r.state()["anchor_pos_ms"] == here - 2_000


def test_far_off_buffering_in_a_quiet_room_is_a_catch_up_not_a_hold(hold_room):
    r = hold_room                                          # fixture clock: 5.2 s after the play
    r.sync("b", "buffering", 0)
    assert r.state()["hold"] is None and r.state()["playing"] is True


def test_ten_second_cap_and_budget_mark_the_buffering_member_behind(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    started = r.clock[0]
    r.clock[0] += 8_000
    rooms.tick_all(r.db, r.clock[0])
    assert r.state()["hold"] is not None                  # still waiting at 8 s
    r.clock[0] += 900
    rooms.tick_all(r.db, r.clock[0])                      # 8.9 s: 8.9 + 1.2 restart > 10 s budget
    st = r.state()
    assert st["playing"] is True and st["hold"] is None
    assert st["anchor_server_ms"] - started <= 10_000 + 1_000
    snap = rooms.get_snapshot(r.db, r.host, r.id)
    assert {m["id"]: m["sync"] for m in snap["members"]}[str(r.b.id)] == "behind"
    # out of the wait-set for the rest of the file: its buffering holds nothing
    r.clock[0] += 5_000
    r.sync("b", "buffering")
    assert r.state()["playing"] is True and r.state()["hold"] is None


def test_budget_is_per_file_and_reset_by_load(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    r.clock[0] += 9_000
    rooms.tick_all(r.db, r.clock[0])
    assert r.sync("b", "buffering")["state"]["hold"] is None        # spent for this file
    r.cmd("next")                                                    # new file: budgets reset
    r.sync("b", "ready", 0)
    r.clock[0] += 3_000
    r.sync("b", "buffering", r.pos())
    assert r.state()["hold"] is not None


def test_controller_pause_clears_a_hold_and_play_resumes_at_once(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    assert r.state()["hold"] is not None
    st = r.cmd("pause")["state"]
    assert st["hold"] is None and st["playing"] is False
    r.sync("b", "ready")
    r.clock[0] += 1_000
    r.sync("c", "buffering", r.pos())                      # paused: no hold can be made
    assert r.state()["hold"] is None
    r.cmd("play")
    r.sync("c", "ready", r.pos())
    r.clock[0] += 2_000
    r.sync("c", "buffering", r.pos())
    assert r.state()["hold"] is not None
    st = r.cmd("play")["state"]
    assert st["hold"] is None and st["playing"] is True and st["anchor_server_ms"] == r.clock[0] + LEAD_MS


def test_seventh_hold_in_a_minute_is_not_created(hold_room):
    r = hold_room
    made = 0
    for i in range(8):
        who = "b" if i % 2 == 0 else "c"
        r.clock[0] += 2_500
        r.sync(who, "buffering")
        if r.state()["hold"] is not None:
            made += 1
            r.sync(who, "ready")
            r.clock[0] += HOLD_MIN_MS
            rooms.tick_all(r.db, r.clock[0])
            assert r.state()["hold"] is None
    assert made == 6
    assert r.state()["playing"] is True


def test_a_client_that_closes_its_stream_stops_holding_the_room(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    assert r.state()["hold"] is not None
    from app.services import live_hub
    live_hub.hub.unsubscribe(r.streams["b"])
    r.clock[0] += 600
    rooms.tick_all(r.db, r.clock[0])
    assert r.state()["hold"] is None and r.state()["playing"] is True


def test_a_member_buffering_with_no_player_does_not_hold(hold_room):
    r = hold_room
    r.sync("b", "buffering", 0, has_player=False)
    assert r.state()["hold"] is None
