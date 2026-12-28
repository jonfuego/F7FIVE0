"""In-process live-event hub for the Server-Sent Events (SSE) live channel.

Why SSE and not WebSockets: both pass the Next standalone `proxy.ts`, but the
browser reaches the API through cookie-to-Bearer BFF route handlers, and a Next
route handler cannot accept a WebSocket `Upgrade`. SSE is a plain long HTTP
response, so it works through the BFF and rides the same route HLS streaming
already uses. See `docs/realtime.md` for the spike results.

Single worker only. The API runs one uvicorn worker (CLAUDE.md), so this hub
living in process memory reaches every connected client. If the API is ever
scaled to multiple workers, this hub would only see the subscribers on its own
worker; a cross-worker fan-out (PostgreSQL LISTEN/NOTIFY, or Redis pub/sub)
would be needed then. That is called out here and in `docs/realtime.md` so the
constraint is not silently violated.

Two ways in:

- `publish(type, data)` goes to EVERY subscriber. It is for system-wide events
  (`library.scan_finished`). A `room.*` type through it raises: a room event
  must reach only the members of that room.
- `publish_to(user_ids, type, data)` goes to the open streams of those users
  only. The member set is computed by the caller at publish time from the
  database, never from anything a client sent.

The hub is transport-agnostic: it deals in `LiveEvent` envelopes and asyncio
queues. The SSE endpoint in `app/api/live.py` owns the wire format.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

log = logging.getLogger("f7five0.live")

# How many events a slow subscriber may fall behind before we drop it. A client
# that cannot keep up (dead TCP connection the OS has not torn down yet) must
# not pin events in memory forever. On overflow the subscriber is dropped and
# its SSE response ends; the client reconnects and the server re-sends state.
_SUBSCRIBER_QUEUE_MAX = 256

# Open streams: per user (a 7th closes that same user's oldest) and in total.
MAX_STREAMS_PER_USER = 6
MAX_STREAMS_TOTAL = 200

# `overflow`: this stream fell 256 events behind and was dropped. Unlike `replaced`, the
# client should reconnect (backoff, then a snapshot): it lost events, not a seat.
BYE_REASONS = ("token_expired", "session_ended", "user_inactive", "replaced", "overflow")


class HubFull(Exception):
    """The server-wide stream cap is reached (the route answers 429)."""


@dataclass(slots=True)
class LiveEvent:
    """A typed event envelope pushed to live-channel subscribers.

    type: a dotted event name, e.g. "library.scan_finished" or "hub.ping".
    data: a JSON-serializable payload (may be None).
    ts:   server UNIX time (seconds, float) when the event was created. Clients
          combine this with the /api/time endpoint to reason about the server
          clock.
    id:   a unique event id, usable as the SSE `id:` field for client dedupe.
    """

    type: str
    data: Any = None
    ts: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_envelope(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data, "ts": self.ts, "id": self.id}


class _Subscriber:
    """One connected client's event queue."""

    __slots__ = ("queue", "user_id", "client_id", "opened_seq", "closed")

    def __init__(self, user_id: Optional[uuid.UUID], client_id: Optional[str] = None,
                 opened_seq: int = 0) -> None:
        self.queue: asyncio.Queue[LiveEvent] = asyncio.Queue(
            maxsize=_SUBSCRIBER_QUEUE_MAX
        )
        self.user_id = user_id
        self.client_id = client_id
        self.opened_seq = opened_seq
        self.closed = False


def _uid(value: Any) -> Optional[str]:
    return None if value is None else str(value)


class LiveHub:
    """Fan-out of `LiveEvent`s to connected subscribers.

    Thread-and-task safe for the one case that matters: `publish` and
    `publish_to` may be called from a background thread (the scheduler, a
    request running in the threadpool). Delivery is handed to the loop the hub
    was bound to with `call_soon_threadsafe`, so publishers never need to be
    async. The subscriber set itself is guarded by a lock because the room
    ticker reads presence from another thread.
    """

    def __init__(self, *, max_per_user: int = MAX_STREAMS_PER_USER,
                 max_total: int = MAX_STREAMS_TOTAL) -> None:
        self._subscribers: set[_Subscriber] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()
        self._opened = itertools.count(1)
        self.max_per_user = max_per_user
        self.max_total = max_total

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the event loop so thread publishers can reach it."""
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    # ---- presence (any thread) -------------------------------------------
    def has_stream(self, user_id: Any) -> bool:
        u = _uid(user_id)
        with self._lock:
            return any(_uid(s.user_id) == u for s in self._subscribers)

    def is_bound(self, user_id: Any, client_id: str) -> bool:
        u = _uid(user_id)
        with self._lock:
            return any(_uid(s.user_id) == u and s.client_id == client_id
                       for s in self._subscribers)

    def bound_clients(self, user_id: Any) -> set[str]:
        u = _uid(user_id)
        with self._lock:
            return {s.client_id for s in self._subscribers
                    if _uid(s.user_id) == u and s.client_id}

    def user_stream_count(self, user_id: Any) -> int:
        u = _uid(user_id)
        with self._lock:
            return sum(1 for s in self._subscribers if _uid(s.user_id) == u)

    # ---- subscribe / unsubscribe -----------------------------------------
    def subscribe(self, user_id: Optional[uuid.UUID] = None,
                  client_id: Optional[str] = None) -> _Subscriber:
        """Add a stream. A 7th stream for the same user closes that user's
        oldest one (`replaced`); so does a new stream that reuses a bound
        `client_id` of the same user. Never touches another user's streams.
        Raises HubFull at the server-wide cap."""
        evict: list[_Subscriber] = []
        with self._lock:
            mine = [s for s in self._subscribers if _uid(s.user_id) == _uid(user_id)]
            if client_id is not None:
                evict.extend(s for s in mine if s.client_id == client_id)
            keep = [s for s in mine if s not in evict]
            keep.sort(key=lambda s: s.opened_seq)
            while user_id is not None and len(keep) + 1 > self.max_per_user:
                evict.append(keep.pop(0))
            if len(self._subscribers) - len(evict) + 1 > self.max_total:
                raise HubFull()
            sub = _Subscriber(user_id, client_id, next(self._opened))
            for s in evict:
                self._subscribers.discard(s)
            self._subscribers.add(sub)
        for s in evict:
            self._bye(s, "replaced")
        log.debug("live subscriber added (now %d)", len(self._subscribers))
        return sub

    def unsubscribe(self, sub: _Subscriber) -> None:
        with self._lock:
            self._subscribers.discard(sub)
        log.debug("live subscriber removed (now %d)", len(self._subscribers))

    # ---- delivery -----------------------------------------------------------
    def _call(self, fn: Callable[..., None], *args: Any) -> None:
        """Run `fn` on the hub's loop: now if we are on it, else marshalled.
        With no loop bound (nothing ever connected) there is nobody to tell."""
        loop = self._loop
        if loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            fn(*args)
        else:
            loop.call_soon_threadsafe(fn, *args)

    def _put(self, sub: _Subscriber, event: LiveEvent) -> None:
        try:
            sub.queue.put_nowait(event)
        except asyncio.QueueFull:
            # Slow/dead client: drop it AND tell its stream to end. The queue is
            # full, so `_bye` empties it first (the stale events are lost anyway)
            # and leaves `hub.bye {overflow}` as the last frame; the client
            # reconnects and fetches a snapshot. Without the bye the SSE loop
            # would idle on heartbeats outside every cap and show as away.
            log.warning("dropping slow live subscriber (queue full)")
            self.unsubscribe(sub)
            self._bye(sub, "overflow")

    def _deliver(self, event: LiveEvent) -> None:
        """Push one event to every subscriber. Runs on the event loop."""
        with self._lock:
            subs = list(self._subscribers)
        for sub in subs:
            self._put(sub, event)

    def _deliver_to(self, user_ids: frozenset[str], event: LiveEvent) -> None:
        with self._lock:
            subs = [s for s in self._subscribers if _uid(s.user_id) in user_ids]
        for sub in subs:
            self._put(sub, event)

    def _bye(self, sub: _Subscriber, reason: str) -> None:
        """Tell one stream to say goodbye and end: queued events are dropped,
        `hub.bye {reason}` is the last frame. Safe from any thread."""
        def _do() -> None:
            sub.closed = True
            while True:
                try:
                    sub.queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            sub.queue.put_nowait(LiveEvent("hub.bye", {"reason": reason}))
        self._call(_do)

    def publish(self, event: LiveEvent) -> None:
        """Publish an event to ALL subscribers (system-wide events only).

        Safe from any thread. If called on the hub's own event loop the
        delivery is immediate; from another thread it is marshalled onto the
        loop with `call_soon_threadsafe`. When no loop is bound yet (nothing
        has ever connected) the event is simply dropped: nobody is listening.
        A `room.*` event raises: it must go through `publish_to`.
        """
        if event.type.startswith("room."):
            raise ValueError("room events go through publish_to, never the broadcast publish")
        self._call(self._deliver, event)

    def publish_event(self, type: str, data: Any = None) -> LiveEvent:
        """Convenience: build a `LiveEvent` and publish it. Returns the event
        (handy for tests and for logging the generated id)."""
        event = LiveEvent(type=type, data=data)
        self.publish(event)
        return event

    def publish_to(self, user_ids: Iterable[Any], type: str, data: Any = None) -> LiveEvent:
        """Publish to the open streams of exactly these users."""
        event = LiveEvent(type=type, data=data)
        targets = frozenset(u for u in (_uid(x) for x in user_ids) if u)
        if targets:
            self._call(self._deliver_to, targets, event)
        return event


# Process-wide singleton. Other server code publishes through `hub` or the
# module-level helpers; the SSE endpoint subscribes through it. Callers must
# look it up as `live_hub.hub` at call time (tests swap it).
hub = LiveHub()


def publish(type: str, data: Any = None) -> LiveEvent:
    """Module-level publish API for other server code.

    Example (from a scheduler job):

        from app.services import live_hub
        live_hub.publish("library.scan_finished", {"ok": True})
    """
    return hub.publish_event(type, data)


def publish_to(user_ids: Iterable[Any], type: str, data: Any = None) -> LiveEvent:
    return hub.publish_to(user_ids, type, data)
