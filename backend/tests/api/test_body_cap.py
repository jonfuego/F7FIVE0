"""The 4 KB request-body cap on room routes, counted on the bytes read (Sentinel S1;
Range A acceptance 10)."""
from __future__ import annotations

import asyncio
import http.client
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.body_cap import BodyCapMiddleware
from app.main import app
from app.services import rooms

from tests.live_support import live_server  # noqa: F401
from tests.rooms_support import auth_for, enable_rooms, mk_movie_file, mk_user

LIMIT = 4096


class Stub:
    def __init__(self):
        self.calls = 0
        self.body = b""

    async def __call__(self, scope, receive, send):
        self.calls += 1
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body", False):
                break
        self.body = body
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


def drive(mw, path, chunks, headers=()):
    """Run one request through the middleware with a hand-built ASGI conversation."""
    sent = []
    queue = list(chunks)

    async def receive():
        if queue:
            body = queue.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(queue)}
        return {"type": "http.disconnect"}

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "path": path, "method": "POST",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers]}
    asyncio.run(mw(scope, receive, send))
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), None)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body


def test_a_chunked_body_with_no_content_length_is_cut_at_the_limit():
    stub = Stub()
    status, body = drive(BodyCapMiddleware(stub), "/api/rooms", [b"x" * 1024] * 5)
    assert status == 413 and json.loads(body) == {"detail": "body_too_large"}
    assert stub.calls == 0                                   # the handler never ran


def test_five_kb_in_one_kb_chunks_is_413_and_four_kb_is_not():
    stub = Stub()
    assert drive(BodyCapMiddleware(stub), "/api/rooms/abc/commands", [b"x" * 1024] * 5)[0] == 413
    assert stub.calls == 0
    status, _ = drive(BodyCapMiddleware(stub), "/api/rooms/abc/commands", [b"x" * 1024] * 4)
    assert status == 200 and stub.calls == 1 and len(stub.body) == LIMIT


def test_a_body_longer_than_its_declared_content_length_is_413():
    stub = Stub()
    status, _ = drive(BodyCapMiddleware(stub), "/api/rooms", [b"x" * 3000, b"x" * 2000],
                      headers=[("content-length", "10")])
    assert status == 413 and stub.calls == 0


def test_a_declared_length_over_the_limit_is_refused_before_reading():
    stub = Stub()
    status, _ = drive(BodyCapMiddleware(stub), "/api/rooms", [b"{}"],
                      headers=[("content-length", "5000")])
    assert status == 413 and stub.calls == 0


def test_a_small_body_is_replayed_to_the_handler_unchanged():
    stub = Stub()
    status, _ = drive(BodyCapMiddleware(stub), "/api/rooms", [b'{"a":', b'1}'])
    assert status == 200 and stub.body == b'{"a":1}' and stub.calls == 1


def test_only_room_paths_are_capped():
    stub = Stub()
    mw = BodyCapMiddleware(stub)
    big = [b"x" * 1024] * 8
    assert drive(mw, "/api/auth/login", big)[0] == 200
    assert drive(mw, "/api/roomsfoo", big)[0] == 200
    assert drive(mw, "/api/admin/library/organizer", big)[0] == 200
    assert drive(mw, "/api/rooms", big)[0] == 413
    assert drive(mw, "/api/rooms/", big)[0] == 413


def test_a_client_that_disconnects_mid_body_never_reaches_the_handler():
    stub = Stub()
    sent = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(m):
        sent.append(m)

    asyncio.run(BodyCapMiddleware(stub)({"type": "http", "path": "/api/rooms", "headers": []},
                                        receive, send))
    assert stub.calls == 0 and sent == []


def test_mutant_cap_by_content_length_only_lets_a_chunked_body_through():
    """Negative control: the cap Sentinel S1 rejected. The chunked case above fails
    against it (the handler runs with 5 KB)."""
    class LengthOnly(BodyCapMiddleware):
        async def __call__(self, scope, receive, send):
            for name, value in scope.get("headers", []):
                if name == b"content-length" and int(value) > self.limit:
                    return await self._too_large(send)
            await self.app(scope, receive, send)

    stub = Stub()
    status, _ = drive(LengthOnly(stub), "/api/rooms", [b"x" * 1024] * 5)
    assert status == 200 and stub.calls == 1 and len(stub.body) == 5 * 1024


def test_the_real_app_answers_413_before_auth_or_routing(db_session):
    from app.api.deps import get_db

    def override():
        yield db_session
    app.dependency_overrides[get_db] = override
    try:
        c = TestClient(app)
        r = c.post("/api/rooms", content=b"x" * 5000, headers={"content-type": "application/json"})
        assert r.status_code == 413 and r.json() == {"detail": "body_too_large"}   # not 401
        r = c.post("/api/auth/login", content=b"x" * 5000, headers={"content-type": "application/json"})
        assert r.status_code == 422                                              # not capped
        c.close()
    finally:
        app.dependency_overrides.clear()


def test_a_chunked_post_to_a_real_server_is_413_and_the_handler_never_runs(live_server, monkeypatch):
    called = []
    monkeypatch.setattr(rooms, "create_room", lambda *a, **k: called.append(1))
    with live_server.session() as s:
        enable_rooms(s)
        u = mk_user(s, "chunky")
        hdr, _ = auth_for(s, u)
    conn = http.client.HTTPConnection("127.0.0.1", live_server.port, timeout=10)
    conn.putrequest("POST", "/api/rooms")
    conn.putheader("Authorization", hdr["Authorization"])
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Transfer-Encoding", "chunked")
    conn.endheaders()
    try:
        for _ in range(5):
            chunk = b"x" * 1024
            conn.send(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
        conn.send(b"0\r\n\r\n")
    except OSError:
        pass                                                  # the server may close first
    resp = conn.getresponse()
    assert resp.status == 413 and json.loads(resp.read()) == {"detail": "body_too_large"}
    conn.close()
    assert called == []


def test_the_admin_rooms_routes_are_capped_too(db_session):
    """Sentinel N2 / Checker nit: PUT /api/admin/rooms/settings is covered, other
    admin paths are not."""
    from app.api.deps import get_db

    def override():
        yield db_session
    app.dependency_overrides[get_db] = override
    try:
        c = TestClient(app)
        r = c.put("/api/admin/rooms/settings", content=b"x" * 5000,
                  headers={"content-type": "application/json"})
        assert r.status_code == 413 and r.json() == {"detail": "body_too_large"}
        r = c.post("/api/admin/rooms/abc/end", content=b"x" * 5000,
                   headers={"content-type": "application/json"})
        assert r.status_code == 413
        r = c.post("/api/admin/library/organizer", content=b"x" * 5000,
                   headers={"content-type": "application/json"})
        assert r.status_code != 413                      # a different admin area: not capped
        c.close()
    finally:
        app.dependency_overrides.clear()
