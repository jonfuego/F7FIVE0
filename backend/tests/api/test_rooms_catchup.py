"""Catch-up never holds the room (Checker B3; Range A acceptance 13), and the
`client_id` binding rules (acceptance 14)."""
from __future__ import annotations

import uuid

import pytest

from app.services import live_hub, room_limits, rooms
from app.services.room_clock import LEAD_MS
from app.services.room_limits import RateLimited

from tests.api.test_rooms_hold import T0, events, hold_room  # noqa: F401  (fixture)
from tests.rooms_support import drain, open_stream


def hold_events(r):
    out = []
    for who in r.streams:
        out += [e for e in events(r, who) if e.data["cmd"] == "hold"]
    return out


def test_a_joiner_on_a_slow_transcode_never_holds_the_room(hold_room):
    r = hold_room
    late = r.c
    # c "joins" with a fresh client (a new app launch) and needs 6 s to start playing
    s, cid = open_stream(late)
    for t_ms in (0, 1_000, 3_000, 6_000):
        r.clock[0] += 1_000 if t_ms else 0
        rooms.report_sync(r.db, late, r.id, client_id=cid, state="catching_up",
                          has_player=True, pos_ms=0, rev=0)
    r.clock[0] += 500
    rooms.report_sync(r.db, late, r.id, client_id=cid, state="buffering", has_player=True,
                      pos_ms=0, rev=0)                      # even a stray buffering report
    assert hold_events(r) == []
    assert r.state()["playing"] is True and r.state()["hold"] is None


def test_a_joiner_buffering_inside_the_quiet_window_never_holds(hold_room):
    """The exemption itself, not the 2000 ms backstop: right after a seek the room is
    inside its 5 s quiet window, where the backstop does not apply. A client that was
    catching up and reports buffering must still not hold."""
    r = hold_room
    r.cmd("seek", 120_000)
    r.clock[0] += 400
    for s in r.streams.values():
        drain(s)
    r.sync("b", "catching_up", 0)                            # 120 s away from the room
    r.sync("b", "buffering", 0)
    assert hold_events(r) == [] and r.state()["hold"] is None


def test_a_member_recovering_from_behind_inside_the_quiet_window_never_holds(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    r.clock[0] += 9_000
    rooms.tick_all(r.db, r.clock[0])                          # b is behind
    r.cmd("seek", 200_000)
    r.clock[0] += 400
    for s in r.streams.values():
        drain(s)
    r.sync("b", "buffering", 0)
    assert hold_events(r) == [] and r.state()["hold"] is None


def test_a_member_recovering_from_behind_never_holds(hold_room):
    r = hold_room
    r.sync("b", "buffering")
    r.clock[0] += 9_000
    rooms.tick_all(r.db, r.clock[0])                        # b is now behind
    drain(r.streams["host"]); drain(r.streams["c"]); drain(r.streams["b"])
    r.sync("b", "buffering", 0)                              # recovering: buffering from far back
    r.sync("b", "buffering", r.pos() - 100)                  # ... and from close by
    assert hold_events(r) == [] and r.state()["hold"] is None


def test_a_drift_hard_seek_never_holds(hold_room):
    r = hold_room
    r.sync("b", "catching_up", 100)                          # the hard seek starts a catch-up
    r.sync("b", "buffering", 100)                            # its own buffering while it seeks
    assert hold_events(r) == [] and r.state()["hold"] is None


@pytest.mark.parametrize("transition", ["play", "pause_play", "seek", "next"])
def test_buffering_after_a_transition_does_hold(hold_room, transition):
    r = hold_room
    if transition == "pause_play":
        r.cmd("pause")
        r.cmd("play")
    elif transition == "seek":
        r.cmd("seek", 120_000)
    elif transition == "next":
        r.cmd("next")
    else:
        r.cmd("pause")
        r.cmd("play")
    r.clock[0] += LEAD_MS + 800
    for s in r.streams.values():
        drain(s)
    r.sync("c", "buffering", r.pos())
    assert r.state()["hold"] is not None


def test_a_client_stuck_catching_up_for_15_seconds_becomes_behind(hold_room):
    r = hold_room
    r.sync("b", "catching_up", 0)
    r.clock[0] += 14_900
    rooms.tick_all(r.db, r.clock[0])
    snap = rooms.get_snapshot(r.db, r.host, r.id)
    assert {m["id"]: m["sync"] for m in snap["members"]}[str(r.b.id)] == "buffering"
    r.clock[0] += 200
    rooms.tick_all(r.db, r.clock[0])
    snap = rooms.get_snapshot(r.db, r.host, r.id)
    assert {m["id"]: m["sync"] for m in snap["members"]}[str(r.b.id)] == "behind"


def member_syncs(r, who, user):
    """The sync labels `who` was told about `user`, in order (drains the stream)."""
    return [e.data["sync"] for e in events(r, who, "room.member_sync")
            if e.data["user_id"] == str(user.id)]


def test_a_joiner_going_catching_up_behind_ready_through_ticks_alone_reaches_the_others(hold_room):
    """The icon other members see for a joiner must follow the label through the
    ticker: catching_up -> behind (15 s) and behind -> ready (10 s in the zone) are
    moved by `tick` with no report from the joiner, and each change is announced."""
    r = hold_room
    r.sync("b", "catching_up", 0)
    assert member_syncs(r, "host", r.b) == ["buffering"]            # the report path (already worked)
    assert member_syncs(r, "c", r.b) == ["buffering"]

    r.clock[0] += 15_100
    rooms.tick_all(r.db, r.clock[0])                                  # tick alone: -> behind
    assert member_syncs(r, "host", r.b) == ["behind"]
    assert member_syncs(r, "c", r.b) == ["behind"]

    r.sync("b", "ready")                                            # back in the zone: still behind
    assert member_syncs(r, "host", r.b) == []
    r.clock[0] += 5_000
    rooms.tick_all(r.db, r.clock[0])
    assert member_syncs(r, "host", r.b) == []                         # no change, no event

    r.clock[0] += 5_100
    rooms.tick_all(r.db, r.clock[0])                                  # tick alone: 10 s in the zone -> ready
    assert member_syncs(r, "host", r.b) == ["ready"]
    assert member_syncs(r, "c", r.b) == ["ready"]
    snap = rooms.get_snapshot(r.db, r.host, r.id)
    assert {m["id"]: m["sync"] for m in snap["members"]}[str(r.b.id)] == "ready"


# ---- client_id (acceptance 14) ---------------------------------------------------------
def test_sync_from_an_unbound_client_id_is_409_unknown_client(hold_room):
    r = hold_room
    with pytest.raises(rooms.RoomError) as e:
        rooms.report_sync(r.db, r.b, r.id, client_id=str(uuid.uuid4()), state="ready",
                          has_player=True, pos_ms=0, rev=0)
    assert (e.value.status, e.value.code) == (409, "unknown_client")
    other = uuid.UUID(r.cid["c"])                             # c's id presented by b: not b's stream
    with pytest.raises(rooms.RoomError) as e:
        rooms.report_sync(r.db, r.b, r.id, client_id=str(other), state="ready",
                          has_player=True, pos_ms=0, rev=0)
    assert e.value.code == "unknown_client"


def test_the_binding_drops_with_the_stream_and_the_sync_state_30s_later(hold_room):
    r = hold_room
    r.sync("b", "ready")
    live_hub.hub.unsubscribe(r.streams["b"])
    with pytest.raises(rooms.RoomError) as e:
        r.sync("b", "ready")
    assert e.value.code == "unknown_client"
    rooms.tick_all(r.db, r.clock[0] + 1_000)
    assert r.cid["b"] in rooms.runtime(r.id).brain.clients
    assert rooms.runtime(r.id).brain.clients[r.cid["b"]].state == "away"
    rooms.tick_all(r.db, r.clock[0] + 31_000)
    assert r.cid["b"] not in rooms.runtime(r.id).brain.clients


def test_a_fourth_player_client_is_409_too_many_clients(hold_room):
    r = hold_room
    extra = []
    for i in range(2):
        s, cid = open_stream(r.b)
        extra.append((s, cid))
        rooms.report_sync(r.db, r.b, r.id, client_id=cid, state="ready", has_player=True,
                          pos_ms=r.pos(), rev=0)
    s4, cid4 = open_stream(r.b)                               # b now has 4 open streams
    with pytest.raises(rooms.RoomError) as e:
        rooms.report_sync(r.db, r.b, r.id, client_id=cid4, state="ready", has_player=True,
                          pos_ms=r.pos(), rev=0)
    assert (e.value.status, e.value.code) == (409, "too_many_clients")
    # a client without a player (the phone chat) is not counted
    assert rooms.report_sync(r.db, r.b, r.id, client_id=cid4, state="ready", has_player=False,
                             pos_ms=0, rev=0)["rev"] >= 0


def test_ten_relaunches_leave_no_stale_slot(hold_room):
    r = hold_room
    for _ in range(10):
        s, cid = open_stream(r.b)
        rooms.report_sync(r.db, r.b, r.id, client_id=cid, state="ready", has_player=True,
                          pos_ms=r.pos(), rev=0)
        live_hub.hub.unsubscribe(s)                           # the app dies
    s, cid = open_stream(r.b)
    assert rooms.report_sync(r.db, r.b, r.id, client_id=cid, state="ready", has_player=True,
                             pos_ms=r.pos(), rev=0)["rev"] >= 0


def test_the_per_user_sync_limit_holds_when_every_request_uses_a_new_id(hold_room):
    r = hold_room
    room_limits.windows.reset()                                # the fixture's own reports
    for _ in range(room_limits.SYNC_USER[0]):
        with pytest.raises(rooms.RoomError) as e:              # made-up ids: refused, but counted
            rooms.report_sync(r.db, r.c, r.id, client_id=str(uuid.uuid4()), state="ready",
                              has_player=False, pos_ms=0, rev=0)
        assert e.value.code == "unknown_client"
    with pytest.raises(RateLimited):
        rooms.report_sync(r.db, r.c, r.id, client_id=str(uuid.uuid4()), state="ready",
                          has_player=False, pos_ms=0, rev=0)


def test_per_client_sync_limit(hold_room):
    r = hold_room
    with pytest.raises(RateLimited):
        for _ in range(room_limits.SYNC_CLIENT[0] + 1):
            rooms.report_sync(r.db, r.b, r.id, client_id=r.cid["b"], state="ready",
                              has_player=True, pos_ms=r.pos(), rev=0)
