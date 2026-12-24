"""Fan-out and spoofing (spec 10.4): an event reaches exactly the members of the room it
belongs to, the member set comes from the database at publish time, and a removed
member hears `room.removed` and then nothing."""
from __future__ import annotations

import uuid

import pytest

from app.services import live_hub, rooms
from app.services.live_hub import LiveEvent

from tests.rooms_support import drain, enable_rooms, mk_movie_file, mk_user, open_stream, types


def _room(db, host, others, mf):
    snap = rooms.create_room(db, host, mf.id)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, host, rid, [u.id for u in others])
    for u in others:
        rooms.join_room(db, u, rid)
    return rid


@pytest.fixture()
def two_rooms(db_session):
    db = db_session
    enable_rooms(db)
    w = type("W", (), {})()
    w.db = db
    mf = mk_movie_file(db, duration_sec=3600)
    w.h1, w.m1, w.h2, w.m2, w.out = (mk_user(db, n) for n in ("h1", "m1", "h2", "m2", "out"))
    w.a = _room(db, w.h1, [w.m1], mf)
    w.b = _room(db, w.h2, [w.m2], mf)
    w.s = {n: open_stream(u)[0] for n, u in (("h1", w.h1), ("m1", w.m1), ("h2", w.h2),
                                              ("m2", w.m2), ("out", w.out))}
    for s in w.s.values():
        drain(s)
    return w


def _activity_in_a(w):
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "play")
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "seek", 90_000)
    rooms.set_member_control(w.db, w.h1, w.a, w.m1.id, True)
    rooms.patch_room(w.db, w.h1, w.a, everyone_controls=True)
    rooms.report_sync(w.db, w.m1, w.a, client_id=_cid(w, "m1"), state="buffering",
                      has_player=True, pos_ms=0, rev=0)


def _cid(w, name):
    return next(iter(live_hub.hub.bound_clients({"h1": w.h1, "m1": w.m1}[name].id)))


def test_a_user_in_room_a_never_receives_room_b_events_and_vice_versa(two_rooms):
    w = two_rooms
    _activity_in_a(w)
    assert {"room.state", "room.members"} <= set(types(drain(w.s["m1"])))
    assert "room.state" in types(drain(w.s["h1"]))
    for other in ("h2", "m2", "out"):
        assert drain(w.s[other]) == [], other
    rooms.apply_command(w.db, w.h2, w.b, str(uuid.uuid4()), "pause")
    rooms.set_member_control(w.db, w.h2, w.b, w.m2.id, True)
    assert drain(w.s["h1"]) == [] and drain(w.s["m1"]) == []
    assert "room.members" in types(drain(w.s["m2"]))


def test_invites_reach_only_the_invitee_and_ending_reaches_only_members(two_rooms):
    w = two_rooms
    rooms.invite(w.db, w.h1, w.a, [w.out.id])
    assert types(drain(w.s["out"])) == ["room.invite"]
    for n in ("h1", "m1", "h2", "m2"):
        assert "room.invite" not in types(drain(w.s[n]))
    rooms.end_room(w.db, w.h1, w.a)
    assert "room.ended" in types(drain(w.s["m1"]))
    assert all("room.ended" not in types(drain(w.s[n])) for n in ("h2", "m2", "out"))


def test_a_removed_member_gets_room_removed_then_nothing(two_rooms):
    w = two_rooms
    rooms.remove_member(w.db, w.h1, w.a, w.m1.id)
    assert types(drain(w.s["m1"])) == ["room.removed"]
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "play")
    rooms.patch_room(w.db, w.h1, w.a, everyone_controls=True)
    assert drain(w.s["m1"]) == []


def test_members_are_read_at_publish_time_from_the_database(two_rooms):
    """A user who joins later gets later events; one who left stops getting them."""
    w = two_rooms
    rooms.invite(w.db, w.h1, w.a, [w.out.id])
    drain(w.s["out"])
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "play")
    assert drain(w.s["out"]) == []                         # invited, not joined: no room.state
    rooms.join_room(w.db, w.out, w.a)
    drain(w.s["out"])
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "pause")
    assert "room.state" in types(drain(w.s["out"]))
    rooms.leave(w.db, w.out, w.a)
    drain(w.s["out"])
    rooms.apply_command(w.db, w.h1, w.a, str(uuid.uuid4()), "play")
    assert drain(w.s["out"]) == []


def test_room_events_cannot_go_through_the_broadcast_publish(two_rooms):
    with pytest.raises(ValueError):
        live_hub.hub.publish_event("room.state", {"room_id": str(two_rooms.a)})
    with pytest.raises(ValueError):
        live_hub.publish("room.members", {})


def test_mutant_that_broadcasts_room_events_leaks_across_rooms(two_rooms, monkeypatch):
    """Negative control: publish room events to everyone (what `publish` would do if
    it did not refuse them) and the cross-room check above fails."""
    w = two_rooms

    def flush_by_broadcast(self):
        items, self.items = self.items, []
        for _ids, type_, data in items:
            live_hub.hub._call(live_hub.hub._deliver, LiveEvent(type_, data))

    monkeypatch.setattr(rooms.Outbox, "flush", flush_by_broadcast)
    _activity_in_a(w)
    assert drain(w.s["h2"]) != [] and drain(w.s["out"]) != []
