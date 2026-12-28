"""The ticker: presence, away and drop timers, host loss, empty and idle rooms,
restart grace, media going away, access lost mid-room, the feature switch
(Range A acceptance 5 and 6, 15; spec 3.6 and 3.8). Time is injected: no sleeps."""
from __future__ import annotations

import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models.media_file import MediaFile
from app.models.room import RoomMember, WatchRoom
from app.services import live_hub, rooms
from app.services.rooms import (
    ACCESS_CHECK_MS, EMPTY_END_MS, HOST_LOST_MS, IDLE_END_MS, MEMBER_DROP_MS,
    PRESENCE_AWAY_MS, RESTART_GRACE_MS,
)

from tests.rooms_support import (
    disable_rooms, drain, enable_rooms, hide_library, mk_library, mk_movie_file, mk_user,
    open_stream, types,
)


@pytest.fixture()
def prs(db_session, monkeypatch):
    db = db_session
    enable_rooms(db)
    base = int(time.time() * 1000)
    clock = [base]
    monkeypatch.setattr(rooms, "clock_ms", lambda: clock[0])
    r = type("R", (), {})()
    r.db, r.clock, r.base = db, clock, base
    r.lib = mk_library(db)
    r.mf = mk_movie_file(db, library=r.lib)
    r.host, r.b, r.c = mk_user(db, "host"), mk_user(db, "bee"), mk_user(db, "cee")
    snap = rooms.create_room(db, r.host, r.mf.id)
    r.id = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, r.host, r.id, [r.b.id, r.c.id])
    rooms.join_room(db, r.b, r.id)
    rooms.join_room(db, r.c, r.id)
    r.streams = {n: open_stream(u) for n, u in (("host", r.host), ("b", r.b), ("c", r.c))}
    rooms._started_ms = base - 10 * RESTART_GRACE_MS           # long after a restart
    r.tick = lambda dt: (clock.__setitem__(0, clock[0] + dt), rooms.tick_all(db, clock[0]))
    r.row = lambda: (db.expire_all(), db.get(WatchRoom, r.id))[1]
    r.status = lambda u: db.scalar(select(RoomMember.status).where(
        RoomMember.room_id == r.id, RoomMember.user_id == u.id))
    r.tick(1_000)
    for s, _cid in r.streams.values():
        drain(s)
    return r


def close(r, name):
    live_hub.hub.unsubscribe(r.streams[name][0])


def presence(r):
    snap = rooms.get_snapshot(r.db, r.host, r.id)
    return {m["id"]: m["presence"] for m in snap["members"]}


def test_a_member_without_a_stream_shows_away_after_30s_and_drops_after_5_minutes(prs):
    r = prs
    close(r, "b")
    r.tick(PRESENCE_AWAY_MS - 1_000)
    assert presence(r)[str(r.b.id)] == "here"                # not yet 30 s
    r.tick(2_000)
    assert presence(r)[str(r.b.id)] == "away"
    assert "room.members" in types(drain(r.streams["c"][0]))
    r.tick(MEMBER_DROP_MS - PRESENCE_AWAY_MS - 5_000)
    assert r.status(r.b) == "joined"
    r.tick(10_000)
    assert r.status(r.b) == "left"
    assert r.row().state == "open"


def test_a_returning_stream_clears_away(prs):
    r = prs
    close(r, "b")
    r.tick(PRESENCE_AWAY_MS + 1_000)
    assert presence(r)[str(r.b.id)] == "away"
    r.streams["b"] = open_stream(r.b)
    r.tick(2_000)
    assert presence(r)[str(r.b.id)] == "here"


def test_host_with_no_stream_for_60s_hands_the_room_to_the_next_member(prs):
    r = prs
    rooms.set_member_control(r.db, r.host, r.id, r.c.id, True)         # c has control: c is next
    close(r, "host")
    r.tick(HOST_LOST_MS - 2_000)
    assert r.row().host_user_id == r.host.id
    r.tick(3_000)
    assert r.row().host_user_id == r.c.id
    assert r.status(r.host) == "joined"                               # a returning ex-host is a member
    assert r.row().state == "open"                                    # playback untouched
    r.streams["host"] = open_stream(r.host)
    me = rooms.get_snapshot(r.db, r.host, r.id)["me"]
    assert me["is_host"] is False and me["has_control"] is False      # until the new host gives control


def test_host_lost_with_nobody_else_here_hands_over_nothing(prs):
    r = prs
    for n in ("host", "b", "c"):
        close(r, n)
    r.tick(HOST_LOST_MS + 5_000)
    assert r.row().host_user_id == r.host.id and r.row().state == "open"


def test_nobody_here_for_5_minutes_ends_the_room(prs):
    r = prs
    for n in ("host", "b", "c"):
        close(r, n)
    r.tick(2_000)                                             # the pass that notices nobody is here
    r.tick(EMPTY_END_MS - 5_000)
    assert r.row().state == "open"
    r.tick(10_000)
    assert (r.row().state, r.row().ended_reason) == ("ended", "empty")


def test_an_open_room_with_no_activity_for_6_hours_ends_idle(prs):
    r = prs
    row = r.row()
    row.last_activity_at = row.last_activity_at - timedelta(milliseconds=IDLE_END_MS + 60_000)
    r.db.commit()
    r.tick(2_000)
    assert (r.row().state, r.row().ended_reason) == ("ended", "idle")


def test_nobody_is_dropped_for_120s_after_an_api_restart(prs):
    r = prs
    rooms._started_ms = r.clock[0] - 30_000                    # the API restarted 30 s ago
    close(r, "host")
    r.tick(HOST_LOST_MS + 5_000)                               # would be past 60 s: but within grace
    assert r.row().host_user_id == r.host.id
    r.tick(RESTART_GRACE_MS)
    assert r.row().host_user_id != r.host.id


def test_a_file_that_goes_missing_ends_the_room_media_gone(prs):
    r = prs
    from datetime import datetime, timezone
    r.mf.missing_since = datetime.now(timezone.utc)
    r.db.commit()
    r.tick(ACCESS_CHECK_MS + 1_000)
    assert (r.row().state, r.row().ended_reason) == ("ended", "media_gone")
    ev = drain(r.streams["b"][0])
    assert [e.data["reason"] for e in ev if e.type == "room.ended"] == ["media_gone"]


def test_a_deleted_file_ends_the_room_on_the_next_tick(prs):
    r = prs
    r.db.delete(r.db.get(MediaFile, r.mf.id))
    r.db.commit()
    r.tick(2_000)
    assert (r.row().state, r.row().ended_reason) == ("ended", "media_gone")


def test_a_library_hidden_mid_room_removes_the_member_within_30s(prs):
    r = prs
    hide_library(r.db, r.b, r.lib)
    r.tick(ACCESS_CHECK_MS + 1_000)
    assert r.status(r.b) == "left" and r.status(r.c) == "joined"
    ev = drain(r.streams["b"][0])
    assert [e.data["reason"] for e in ev if e.type == "room.removed"] == ["no_access"]
    with pytest.raises(rooms.RoomError) as e:
        rooms.get_snapshot(r.db, r.b, r.id)
    assert e.value.status == 404


def test_a_disabled_account_is_removed_by_the_ticker(prs):
    r = prs
    r.c.is_active = False
    r.db.commit()
    r.tick(ACCESS_CHECK_MS + 1_000)
    assert r.status(r.c) == "left"


def test_a_read_by_a_member_who_lost_access_is_404_and_drops_them(prs):
    r = prs
    hide_library(r.db, r.b, r.lib)
    with pytest.raises(rooms.RoomError) as e:
        rooms.get_snapshot(r.db, r.b, r.id)
    assert (e.value.status, e.value.code) == (404, "room_not_found")
    assert r.status(r.b) == "left"


def test_turning_rooms_off_ends_every_room_on_the_next_tick(prs):
    r = prs
    disable_rooms(r.db)
    r.tick(2_500)
    assert (r.row().state, r.row().ended_reason) == ("ended", "disabled")
    assert [e.data["reason"] for e in drain(r.streams["b"][0]) if e.type == "room.ended"] == ["disabled"]
    with pytest.raises(rooms.RoomError) as e:
        rooms.get_snapshot(r.db, r.host, r.id)
    assert (e.value.status, e.value.code) == (404, "feature_disabled")


def test_the_ticker_survives_a_failing_room(prs, monkeypatch):
    r = prs
    other_host = mk_user(r.db, "other")
    rooms.create_room(r.db, other_host, r.mf.id)
    real = rooms._tick_room
    calls = []

    def flaky(db, room_id, now, settings):
        calls.append(room_id)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(db, room_id, now, settings)

    monkeypatch.setattr(rooms, "_tick_room", flaky)
    assert rooms.tick_all(r.db, r.clock[0] + 1_000) == 2
    assert len(calls) == 2


def test_a_member_whose_stream_overflowed_is_told_to_reconnect_and_shows_away_until_it_does(prs):
    """Sentinel S1-1 / Checker S2. Before the fix the dropped stream kept idling on
    heartbeats: the client thought it was connected while the room saw it leave."""
    r = prs
    sub, _cid = r.streams["b"]
    for i in range(300):                                     # nobody reads this stream
        live_hub.hub.publish_to([r.b.id], "room.members", {"n": i})
    left = drain(sub)
    assert types(left) == ["hub.bye"] and left[0].data == {"reason": "overflow"}
    assert not live_hub.hub.has_stream(r.b.id)
    r.tick(PRESENCE_AWAY_MS + 1_000)
    assert presence(r)[str(r.b.id)] == "away"
    r.streams["b"] = open_stream(r.b)                        # the client reconnects on hub.bye
    r.tick(1_000)
    assert presence(r)[str(r.b.id)] == "here"
