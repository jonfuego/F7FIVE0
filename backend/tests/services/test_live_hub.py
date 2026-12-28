"""Unit tests for the in-process live hub (item 8b).

These exercise the hub without an event loop or HTTP: the envelope shape, that a
publish with no loop bound is a harmless no-op, and that same-loop delivery
reaches a subscriber's queue.
"""
from __future__ import annotations

import asyncio
import uuid

from app.services import live_hub
from app.services.live_hub import LiveEvent, LiveHub


def test_envelope_shape():
    e = LiveEvent(type="x.y", data={"a": 1})
    env = e.to_envelope()
    assert set(env) == {"type", "data", "ts", "id"}
    assert env["type"] == "x.y"
    assert env["data"] == {"a": 1}
    assert isinstance(env["ts"], float)
    assert isinstance(env["id"], str) and env["id"]


def test_publish_with_no_loop_is_noop():
    # A fresh hub has no loop bound: publishing must not raise even though there
    # are no listeners (the scheduler may fire before anyone connects).
    hub = LiveHub()
    ev = hub.publish_event("library.scan_finished", {"ok": True})
    assert ev.type == "library.scan_finished"
    assert hub.subscriber_count == 0


def test_same_loop_delivery_reaches_subscriber():
    async def _run():
        hub = LiveHub()
        hub.bind_loop(asyncio.get_running_loop())
        sub = hub.subscribe(user_id=uuid.uuid4())
        hub.publish_event("hub.test", {"n": 7})
        event = await asyncio.wait_for(sub.queue.get(), timeout=1.0)
        assert event.type == "hub.test"
        assert event.data == {"n": 7}
        hub.unsubscribe(sub)
        assert hub.subscriber_count == 0

    asyncio.run(_run())


def test_module_publish_uses_singleton():
    # The module-level publish() targets the shared `hub`. With no loop bound in
    # a unit-test process it is a no-op but still returns the built event.
    ev = live_hub.publish("library.scan_finished", {"ping": True})
    assert ev.type == "library.scan_finished"
    assert ev.data == {"ping": True}


# ---- rooms: addressed delivery, caps, goodbye (spec 5 and 10.4) ----------------------
import pytest  # noqa: E402

from app.services.live_hub import HubFull  # noqa: E402
from tests.rooms_support import ImmediateLoop, drain, types  # noqa: E402


def _hub(**kw) -> LiveHub:
    hub = LiveHub(**kw)
    hub.bind_loop(ImmediateLoop())
    return hub


def test_publish_to_reaches_only_the_named_users():
    hub = _hub()
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sa, sb, sc = hub.subscribe(a), hub.subscribe(b), hub.subscribe(c)
    hub.publish_to([a, b], "room.state", {"n": 1})
    assert types(drain(sa)) == ["room.state"]
    assert types(drain(sb)) == ["room.state"]
    assert drain(sc) == []
    hub.publish_to([], "room.state", {"n": 2})          # nobody is a valid audience
    assert drain(sa) == []


def test_publish_to_reaches_every_stream_of_a_user():
    hub = _hub()
    a = uuid.uuid4()
    s1, s2 = hub.subscribe(a, "c1"), hub.subscribe(a, "c2")
    hub.publish_to([str(a)], "room.members", {})        # str and UUID both address a user
    assert len(drain(s1)) == 1 and len(drain(s2)) == 1
    hub.publish_to([a], "room.members", {})
    assert len(drain(s1)) == 1 and len(drain(s2)) == 1


def test_broadcast_publish_refuses_room_events():
    hub = _hub()
    with pytest.raises(ValueError):
        hub.publish_event("room.state", {"x": 1})
    with pytest.raises(ValueError):
        hub.publish(LiveEvent(type="room.message", data={}))
    sub = hub.subscribe(uuid.uuid4())
    hub.publish_event("library.scan_finished", {"ok": True})   # system events still broadcast
    assert types(drain(sub)) == ["library.scan_finished"]


def test_seventh_stream_closes_that_users_own_oldest_with_replaced():
    hub = _hub()
    me, other = uuid.uuid4(), uuid.uuid4()
    theirs = hub.subscribe(other, "o1")
    mine = [hub.subscribe(me, f"c{i}") for i in range(6)]
    assert hub.user_stream_count(me) == 6
    newest = hub.subscribe(me, "c6")
    assert hub.user_stream_count(me) == 6
    first = drain(mine[0])
    assert types(first) == ["hub.bye"] and first[0].data == {"reason": "replaced"}
    for s in mine[1:] + [newest, theirs]:
        assert all(e.type != "hub.bye" for e in drain(s))
    assert hub.user_stream_count(other) == 1             # never another user's stream


def test_a_stream_reusing_a_bound_client_id_replaces_the_old_one():
    hub = _hub()
    me = uuid.uuid4()
    old = hub.subscribe(me, "same")
    new = hub.subscribe(me, "same")
    assert types(drain(old)) == ["hub.bye"]
    assert hub.is_bound(me, "same") and hub.user_stream_count(me) == 1
    assert drain(new) == []


def test_global_cap_refuses_and_a_replacement_does_not_count_twice():
    hub = _hub(max_total=3, max_per_user=2)
    u1, u2, u3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    hub.subscribe(u1, "a"); hub.subscribe(u1, "b"); hub.subscribe(u2, "c")
    with pytest.raises(HubFull):
        hub.subscribe(u3, "d")
    hub.subscribe(u1, "e")                               # u1 is at its own cap: net zero
    assert hub.subscriber_count == 3


def test_presence_helpers():
    hub = _hub()
    me = uuid.uuid4()
    sub = hub.subscribe(me, "cid")
    assert hub.has_stream(me) and hub.is_bound(me, "cid") and not hub.is_bound(me, "x")
    assert hub.bound_clients(me) == {"cid"}
    hub.unsubscribe(sub)
    assert not hub.has_stream(me) and hub.bound_clients(me) == set()


def test_a_subscriber_dropped_on_overflow_is_told_to_end_its_stream():
    """Sentinel S1-1 / Checker S2: a stream whose queue is full is unsubscribed AND
    sent `hub.bye {overflow}` (the stale events are dropped to make room), so its SSE
    loop ends instead of idling on heartbeats outside every cap."""
    from app.services.live_hub import _SUBSCRIBER_QUEUE_MAX

    hub = _hub()
    slow, fine = uuid.uuid4(), uuid.uuid4()
    s_slow, s_fine = hub.subscribe(slow, "slow"), hub.subscribe(fine, "fine")
    for i in range(_SUBSCRIBER_QUEUE_MAX):
        hub.publish_event("x.y", {"i": i})
        drain(s_fine)                                   # the healthy client keeps up
    assert s_slow.queue.full() and hub.user_stream_count(slow) == 1
    hub.publish_event("x.y", {"i": "one too many"})
    left = drain(s_slow)
    assert types(left) == ["hub.bye"] and left[0].data == {"reason": "overflow"}
    assert s_slow.closed and not hub.has_stream(slow)    # out of the caps and presence
    assert hub.user_stream_count(slow) == 0
    assert types(drain(s_fine)) == ["x.y"] and hub.has_stream(fine)   # nobody else is touched
    hub.publish_event("x.y", {"i": "after"})             # the dropped stream gets nothing more
    assert drain(s_slow) == []
    assert "overflow" in live_hub.BYE_REASONS
