"""Live channel: a Server-Sent Events (SSE) stream, plus the server clock.

Transport choice: SSE over WebSockets. Both pass the Next standalone
`proxy.ts`, but a Next route handler cannot accept a WebSocket Upgrade, so the
browser's cookie-to-Bearer BFF only works for plain HTTP. SSE is a plain
long-lived HTTP response, so it also rides the same route HLS already uses.
Keep `Cache-Control: no-transform` below: without it Next gzips the stream on
the proxy path and holds the frames. The spike results and the VM-passthrough
TO-DO list live in `docs/realtime.md`.

Endpoints:
  GET  /api/live?client_id=<uuid>
                            long-lived `text/event-stream`. Requires a Bearer
                            token (the web BFF swaps the cookie for it; the app
                            sends it directly). Rejects with 401 when absent.
  GET  /api/time            server clock for offset estimation.

There is no client-to-server publish route. `POST /api/live/command` let any
signed-in user publish any event type to every connected client; it was removed
before rooms shipped. A feature that needs client-to-server messages gets its own
typed route (rooms: `/api/rooms/{id}/commands`, `/sync`).

Envelope: {"type": "<dotted.name>", "data": <json|null>, "ts": <server unix sec>,
           "id": "<hex>"}

Heartbeat: the server sends a `hub.ping` event every HEARTBEAT_SEC so idle
connections stay open through proxies and the client can detect a dead link.

A stream holds no database connection (see `services/live_session.py`). It ends
with `hub.bye {reason}` when its access token expires, when the user is disabled,
when the session family has no live head or was explicitly revoked, or when it is
replaced (a 7th stream for the same user closes that user's oldest), or when its
queue overflows (`overflow`: the client reconnects and fetches a snapshot).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Annotated, AsyncIterator, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_bearer_token
from app.api.schemas import ServerTimeOut
from app.services import live_hub, live_session

log = logging.getLogger("f7five0.api.live")

router = APIRouter()

# Seconds between server heartbeats on an idle connection. Short enough to keep
# intermediaries (Cloudflare, Caddy) from idling the connection out, long
# enough to be negligible traffic.
HEARTBEAT_SEC = 20.0

# The time-based session check runs this often whatever the traffic (a busy
# stream never reaches a heartbeat tick). Revoke-to-close is at most one
# interval plus the query.
RECHECK_SEC = 20.0


@dataclass
class StreamGuard:
    """What keeps a stream open. `check` returns a `hub.bye` reason or None; it
    is blocking (database) and runs in a worker thread. `deadline` is the access
    token's `exp` in `clock` units. `poll_sec` caps one wait (tests with a fake
    clock use a small value so an advance is seen quickly)."""

    check: Callable[[], Optional[str]]
    recheck_sec: float = RECHECK_SEC
    deadline: Optional[float] = None
    poll_sec: Optional[float] = None


def _sse_frame(event: live_hub.LiveEvent) -> str:
    """Serialize one LiveEvent as an SSE frame.

    `id:` lets the client dedupe / resume; `event:` carries the type so a
    client may bind named listeners; `data:` is the JSON envelope.
    """
    payload = json.dumps(event.to_envelope(), separators=(",", ":"))
    return f"id: {event.id}\nevent: {event.type}\ndata: {payload}\n\n"


def _bye_frame(reason: str) -> bytes:
    return _sse_frame(live_hub.LiveEvent(type="hub.bye", data={"reason": reason})).encode("utf-8")


async def sse_event_stream(
    sub: live_hub._Subscriber,
    *,
    hello_data: dict | None = None,
    heartbeat_sec: float = HEARTBEAT_SEC,
    guard: StreamGuard | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[bytes]:
    """The SSE wire generator for one subscriber.

    Factored out of the route so it is directly unit-testable with asyncio (the
    TestClient does not stream a text/event-stream response incrementally).
    Yields the opening comment, a `hub.hello` event, then one frame per hub
    event, with a `hub.ping` heartbeat on each idle interval. With a `guard` it
    also ends the stream at the token deadline and when the periodic check says
    so, each time after a `hub.bye` frame. Starlette cancels this generator when
    the client disconnects; the caller's finally unsubscribes.
    """
    yield b": connected\n\n"
    hello = live_hub.LiveEvent(type="hub.hello", data=hello_data)
    yield _sse_frame(hello).encode("utf-8")
    next_ping = clock() + heartbeat_sec
    next_check = clock() + guard.recheck_sec if guard else None
    while True:
        now = clock()
        if guard is not None:
            if guard.deadline is not None and now >= guard.deadline:
                yield _bye_frame("token_expired")
                return
            if next_check is not None and now >= next_check:
                next_check = now + guard.recheck_sec
                reason = await asyncio.to_thread(guard.check)
                if reason:
                    yield _bye_frame(reason)
                    return
                now = clock()
        wake = next_ping
        if guard is not None:
            if next_check is not None:
                wake = min(wake, next_check)
            if guard.deadline is not None:
                wake = min(wake, guard.deadline)
        timeout = max(0.0, wake - now)
        if guard is not None and guard.poll_sec is not None:
            timeout = min(timeout, guard.poll_sec)
        try:
            event = await asyncio.wait_for(sub.queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            if clock() >= next_ping:
                ping = live_hub.LiveEvent(type="hub.ping", data=None)
                yield _sse_frame(ping).encode("utf-8")
                next_ping = clock() + heartbeat_sec
            continue
        yield _sse_frame(event).encode("utf-8")
        next_ping = clock() + heartbeat_sec
        if event.type == "hub.bye":
            return


def _parse_client_id(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_client_id")


@router.get("/live")
async def live_stream(
    token: Annotated[str, Depends(get_bearer_token)],
    client_id: Annotated[Optional[str], Query()] = None,
) -> StreamingResponse:
    """Open the live SSE channel for the authenticated user.

    The route depends only on the Bearer header: `authenticate_stream` runs the
    same checks as `current_user` in a session that is closed before the
    response starts, so an open stream holds no pooled database connection.
    """
    ident = await run_in_threadpool(live_session.authenticate_stream, token)
    cid = _parse_client_id(client_id)       # after the token: a bad token is 401, not 422
    hub = live_hub.hub
    # Bind the running loop once so thread publishers (scheduler) can reach it.
    hub.bind_loop(asyncio.get_running_loop())
    try:
        sub = hub.subscribe(user_id=ident.user_id, client_id=cid)
    except live_hub.HubFull:
        raise HTTPException(status_code=429, detail="too_many_streams",
                            headers={"Retry-After": "5"})
    deadline = None
    if ident.exp is not None:
        deadline = time.monotonic() + max(0.0, ident.exp - time.time())
    guard = StreamGuard(
        check=live_session.make_check(ident), recheck_sec=RECHECK_SEC, deadline=deadline,
    )

    async def _gen() -> AsyncIterator[bytes]:
        try:
            async for chunk in sse_event_stream(
                sub,
                hello_data={"user_id": str(ident.user_id), "client_id": cid},
                guard=guard,
            ):
                yield chunk
        finally:
            hub.unsubscribe(sub)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            # Defeat buffering proxies so events flush promptly.
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/time", response_model=ServerTimeOut)
def server_time(response: Response) -> ServerTimeOut:
    """Server clock for client offset / round-trip estimation.

    The client records its own time before the request and after the response,
    subtracts to get the round-trip, and compares the midpoint to `unix_ms` to
    estimate the offset between its clock and the server's. Used so live-channel
    positions and watch-together sync reference one authoritative clock. Never
    cached: a stored answer would be an old clock.
    """
    response.headers["Cache-Control"] = "no-store"
    now = time.time()
    return ServerTimeOut(unix_ms=int(now * 1000), unix_sec=now)
