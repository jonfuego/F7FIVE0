"""The live stream's connection, revocation and expiry rules (spec section 5,
`GET /api/live`; Range A acceptance 7 and 8; Checker B1/B2, Sentinel B1, Checker v2 S1).

Two kinds of test:
- generator level, with an injected clock (no 20 s sleeps): real `authenticate_stream`
  and `recheck_stream` against the real session rows, driven through the real auth
  endpoints (login, refresh, logout, password change, admin disable and revoke,
  device revoke, reuse detection);
- end to end on a real uvicorn server (tests/live_support.py): pool pressure, the
  7th stream, the global cap, the route table.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api import live
from app.api.deps import current_user, get_db
from app.config import settings
from app.main import app
from app.models.user import Session as UserSession, User, UserRole
from app.services import live_hub, live_session
from app.services.security import create_access_token, hash_password, hash_refresh_token

from tests.live_support import SseClient, live_server, small_pool_server  # noqa: F401

PW = "correct-horse-battery"
PW_HASH = hash_password(PW)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


def _user(db, name, role="member"):
    u = User(username=f"{name}-{uuid.uuid4().hex[:6]}", display_name=name, password_hash=PW_HASH,
             role=UserRole(role), is_active=True)
    db.add(u)
    db.commit()
    return u


class Tokens:
    def __init__(self, body):
        self.access, self.refresh = body["access_token"], body["refresh_token"]

    @property
    def sid(self):
        return uuid.UUID(jwt.decode(self.access, options={"verify_signature": False})["sid"])

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.access}"}


class Env:
    def __init__(self, db_session):
        self.db = db_session
        self.user = _user(db_session, "member")
        self.admin = _user(db_session, "admin", role="admin")

        def override():
            yield db_session
        app.dependency_overrides[get_db] = override
        self.c = TestClient(app)
        self.admin_tokens = self.login(self.admin)

    def login(self, user):
        r = self.c.post("/api/auth/login", json={"username": user.username, "password": PW,
                                                 "client_type": "browser"})
        assert r.status_code == 200, r.text
        return Tokens(r.json())

    def refresh(self, refresh_token):
        return self.c.post("/api/auth/refresh", json={"refresh_token": refresh_token})

    def close(self):
        self.c.close()
        app.dependency_overrides.clear()


@pytest.fixture()
def env(db_session):
    e = Env(db_session)
    yield e
    e.close()


class Stream:
    """The real generator, a real hub subscriber, a fake clock, and a pump task that
    collects frames (cancelling `__anext__` would end the generator)."""

    def __init__(self, ident, clock, *, check=None, recheck_sec=20.0, deadline=None):
        self.clock, self.frames = clock, []
        hub = live_hub.hub
        hub.bind_loop(asyncio.get_running_loop())
        self.sub = hub.subscribe(ident.user_id, str(uuid.uuid4()))
        guard = live.StreamGuard(check=check or live_session.make_check(ident),
                                 recheck_sec=recheck_sec, deadline=deadline, poll_sec=0.01)
        self.gen = live.sse_event_stream(self.sub, hello_data={}, heartbeat_sec=1e9,
                                         guard=guard, clock=clock)
        self.task = asyncio.create_task(self._pump())
        self.ended_at = None

    async def _pump(self):
        async for chunk in self.gen:
            for line in chunk.decode().splitlines():
                if line.startswith("data:"):
                    self.frames.append(json.loads(line[5:]))
        self.ended_at = self.clock.t

    @property
    def types(self):
        return [f["type"] for f in self.frames]

    @property
    def bye(self):
        return next((f["data"]["reason"] for f in self.frames if f["type"] == "hub.bye"), None)

    async def advance(self, seconds, *, step=5.0, settle=0.06):
        """Move the fake clock `seconds` in `step` slices, letting the stream run."""
        left = seconds
        while left > 0:
            d = min(step, left)
            self.clock.t += d
            left -= d
            await asyncio.sleep(settle)
            if self.task.done():
                return

    async def finish(self):
        if not self.task.done():
            self.task.cancel()
        try:
            await self.task
        except (asyncio.CancelledError, Exception):
            pass


def _revoke_actions(env, t):
    uid = env.user.id
    return {
        "logout_all": lambda: env.c.post("/api/auth/logout", headers=t.headers, json={}),
        "single_logout": lambda: env.c.post("/api/auth/logout", headers=t.headers,
                                            json={"refresh_token": t.refresh}),
        "password_change": lambda: env.c.post("/api/auth/me/password", headers=t.headers,
                                              json={"current_password": PW,
                                                    "new_password": "another-password-1"}),
        "admin_disable": lambda: env.c.patch(f"/api/auth/users/{uid}",
                                             headers=env.admin_tokens.headers,
                                             json={"is_active": False}),
        "admin_session_revoke": lambda: env.c.delete(f"/api/admin/sessions/{t.sid}",
                                                     headers=env.admin_tokens.headers),
        "device_revoke": lambda: env.c.delete(f"/api/sessions/{t.sid}", headers=t.headers),
    }


EXPECT = {"admin_disable": "user_inactive"}


@pytest.mark.parametrize("action", ["logout_all", "single_logout", "password_change",
                                    "admin_disable", "admin_session_revoke", "device_revoke"])
def test_rotate_then_revoke_ends_the_stream_within_25s(env, action):
    """Sentinel B1 / Checker B2: the stream connects on session S1; the access
    token refreshes (rotation: S1 is stamped revoked+rotated, S2 is the new head);
    the stream stays; a later explicit revoke, which never touches S1, ends it."""
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        t2 = Tokens(env.refresh(t1.refresh).json())                     # rotation
        await s.advance(25)
        assert s.bye is None and not s.task.done(), "rotation alone must not end a stream"
        r = _revoke_actions(env, t2)[action]()
        assert r.status_code in (200, 204), r.text
        revoked_at = clock.t
        await s.advance(25)
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert s.bye == EXPECT.get(action, "session_ended"), s.types
    assert s.ended_at - revoked_at <= 25


def test_reuse_detection_ends_the_stream(env):
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        env.refresh(t1.refresh)
        await s.advance(25)
        assert s.bye is None
        # S1's grace is spent long ago: presenting its token again is reuse
        row = env.db.get(UserSession, t1.sid)
        row.grace_used = True
        row.rotated_at = datetime.now(timezone.utc) - timedelta(seconds=300)
        env.db.commit()
        assert env.refresh(t1.refresh).status_code == 401
        revoked_at = clock.t
        await s.advance(25)
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert s.bye == "session_ended" and s.ended_at - revoked_at <= 25


def test_grace_orphan_then_single_logout_ends_the_stream(env):
    """Checker v2 S1. The refresh response for S2 is lost; the client presents R1
    again inside the 60 s grace and gets S3. S2 is never revoked, so after a single
    logout of S3 the family still has a live head (S2): the stream must end anyway,
    because an explicit revoke touched the family."""
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        t2 = Tokens(env.refresh(t1.refresh).json())                    # S2: its response is lost
        r = env.refresh(t1.refresh)                                     # grace: S3
        assert r.status_code == 200, r.text
        t3 = Tokens(r.json())
        await s.advance(25)
        assert s.bye is None, "grace acceptance is a rotation: the stream stays"
        live_rows = env.db.query(UserSession).filter(
            UserSession.user_id == env.user.id, UserSession.revoked_at.is_(None)).all()
        assert {x.id for x in live_rows} == {t2.sid, t3.sid}
        out = env.c.post("/api/auth/logout", headers=t3.headers, json={"refresh_token": t3.refresh})
        assert out.status_code == 204
        env.db.expire_all()
        assert env.db.get(UserSession, t2.sid).revoked_at is None       # S2 still looks alive
        revoked_at = clock.t
        await s.advance(25)
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert s.bye == "session_ended" and s.ended_at - revoked_at <= 25


def test_grace_orphan_then_device_revoke_ends_the_stream(env):
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        env.refresh(t1.refresh)
        t3 = Tokens(env.refresh(t1.refresh).json())
        assert env.c.delete(f"/api/sessions/{t3.sid}", headers=t3.headers).status_code == 204
        revoked_at = clock.t
        await s.advance(25)
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert s.bye == "session_ended" and s.ended_at - revoked_at <= 25


def test_a_pre_0034_session_without_a_family_is_covered_too(env):
    """Rows from before migration 0034 have family_id NULL: the family is the row's
    own id, and a refresh continues it."""
    plain = "pre-0034-refresh-token-" + uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    row = UserSession(user_id=env.user.id, refresh_token_hash=hash_refresh_token(plain),
                      client_type="browser", last_seen_at=now, expires_at=now + timedelta(days=30),
                      family_id=None)
    env.db.add(row)
    env.db.commit()
    t1 = Tokens({"access_token": create_access_token(env.user.id, "member", row.id),
                 "refresh_token": plain})
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        t2 = Tokens(env.refresh(plain).json())
        await s.advance(25)
        assert s.bye is None
        assert env.c.post("/api/auth/logout", headers=t2.headers, json={}).status_code == 204
        revoked_at = clock.t
        await s.advance(25)
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert s.bye == "session_ended" and s.ended_at - revoked_at <= 25


def test_mutant_check_bound_to_the_connect_time_sid_misses_rotate_then_revoke(env):
    """Negative control (Range A): a re-check that watches only the session row the
    stream connected with stays blind after a rotation, because explicit revokes only
    touch rows whose `revoked_at` is NULL. The same scenario ends the real check."""
    t1 = env.login(env.user)
    clock = FakeClock()

    def sid_bound(ident):
        def check():
            row = env.db.get(UserSession, ident.session_id)
            env.db.refresh(row)
            return "session_ended" if row.revoked_at is not None and row.rotated_at is None else None
        return check

    async def scenario():
        ident = live_session.authenticate_stream(t1.access)
        s = Stream(ident, clock, check=sid_bound(ident))
        await asyncio.sleep(0.05)
        t2 = Tokens(env.refresh(t1.refresh).json())
        env.c.post("/api/auth/logout", headers=t2.headers, json={})
        await s.advance(60)
        await s.finish()
        return s

    s = asyncio.run(scenario())
    assert s.bye is None, "the mutant stays open: the hole the family check closes"


def test_busy_stream_is_still_rechecked_every_20s(env):
    """Checker B2 (ii): an event every 5 s means `hub.ping` never fires, so a check
    tied to heartbeats never runs. The time-based check does."""
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        s = Stream(live_session.authenticate_stream(t1.access), clock)
        await asyncio.sleep(0.05)
        revoked_at = None
        for i in range(12):
            live_hub.hub.publish_event("library.scan_finished", {"i": i})
            await s.advance(5)
            if i == 1:
                assert env.c.post("/api/auth/logout", headers=t1.headers, json={}).status_code == 204
                revoked_at = clock.t
            if s.task.done():
                break
        await s.finish()
        return s, revoked_at

    s, revoked_at = asyncio.run(scenario())
    assert "hub.ping" not in s.types                       # the stream really was busy
    assert s.bye == "session_ended" and s.ended_at - revoked_at <= 25


def test_mutant_check_that_runs_only_on_heartbeat_ticks_misses_a_busy_stream(env):
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        # the check would fire on a heartbeat tick, but a busy stream never has one
        s = Stream(live_session.authenticate_stream(t1.access), clock, recheck_sec=1e12)
        await asyncio.sleep(0.05)
        env.c.post("/api/auth/logout", headers=t1.headers, json={})
        for i in range(12):
            live_hub.hub.publish_event("library.scan_finished", {"i": i})
            await s.advance(5)
        await s.finish()
        return s

    assert asyncio.run(scenario()).bye is None


def test_stream_ends_at_the_token_exp_with_token_expired(env):
    t1 = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        ident = live_session.authenticate_stream(t1.access)
        s = Stream(ident, clock, deadline=clock.t + 300)
        await asyncio.sleep(0.05)
        await s.advance(299)
        assert s.bye is None
        await s.advance(2)
        await s.finish()
        return s

    assert asyncio.run(scenario()).bye == "token_expired"


def test_a_reconnect_after_expiry_with_a_fresh_token_works(env):
    t1 = env.login(env.user)
    t2 = Tokens(env.refresh(t1.refresh).json())
    ident = live_session.authenticate_stream(t2.access)
    assert ident.user_id == env.user.id and ident.exp > time.time()


def test_connect_and_ordinary_requests_agree_on_every_token(env):
    """`current_user` and `authenticate_stream` share `resolve_session_user`: the
    same token gets the same verdict from both."""
    ok = env.login(env.user)
    rotated_old = env.login(env.user)
    env.refresh(rotated_old.refresh)                                 # rotated: grace applies
    revoked = env.login(env.user)
    env.c.delete(f"/api/sessions/{revoked.sid}", headers=ok.headers)
    inactive_user = _user(env.db, "gone")
    inactive = env.login(inactive_user)
    inactive_user.is_active = False
    env.db.commit()
    expired = Tokens({"access_token": jwt.encode(
        {"sub": str(env.user.id), "role": "member", "sid": str(ok.sid), "typ": "access",
         "iat": int(time.time()) - 100, "exp": int(time.time()) - 50},
        settings.jwt_secret, algorithm="HS256"), "refresh_token": ""})
    for name, tok in (("valid", ok), ("rotated, in grace", rotated_old), ("revoked", revoked),
                      ("inactive user", inactive), ("expired", expired),
                      ("garbage", Tokens({"access_token": "nope", "refresh_token": ""}))):
        http = env.c.get("/api/auth/me", headers=tok.headers)
        try:
            live_session.authenticate_stream(tok.access)
            stream_status, stream_detail = 200, None
        except HTTPException as e:
            stream_status, stream_detail = e.status_code, e.detail
        assert http.status_code == stream_status, name
        if stream_status != 200:
            assert http.json()["detail"] == stream_detail, name


def test_the_stream_route_depends_on_no_database_session():
    """Checker B1: neither `current_user` nor `get_db` may be in the route's
    dependency tree, or its teardown would hold a pooled connection until the
    stream ends."""
    for inc in app.routes:
        original = getattr(inc, "original_router", None)
        if original is None:
            continue
        for r in original.routes:
            if isinstance(r, APIRoute) and r.path == "/live":
                seen, todo = set(), list(r.dependant.dependencies)
                while todo:
                    d = todo.pop()
                    seen.add(d.call)
                    todo.extend(d.dependencies)
                assert current_user not in seen and get_db not in seen
                return
    pytest.fail("route /live not found")


# ---- end to end on a real server -------------------------------------------------------
def _login_http(srv, username):
    import httpx

    r = httpx.post(f"{srv.base}/api/auth/login", json={"username": username, "password": PW,
                                                       "client_type": "browser"})
    assert r.status_code == 200, r.text
    return r.json()


def _seed_user(srv, name, role="member"):
    with srv.session() as s:
        u = _user(s, name, role)
        return u.id, u.username


def test_pool_is_not_held_by_open_streams(small_pool_server):
    """Checker B1: with the pool shrunk to 2 connections (no overflow, 1 s checkout
    timeout) six open streams must not stop an ordinary request. Counts checkouts
    too: no connection may be checked out while streams are open."""
    import httpx

    srv = small_pool_server
    _uid, username = _seed_user(srv, "viewer")
    tok = _login_http(srv, username)
    streams = [SseClient(srv.port, tok["access_token"], str(uuid.uuid4())) for _ in range(6)]
    try:
        for s in streams:
            assert s.status == 200 and s.wait_for("hub.hello", 5), s.body_if_error
        time.sleep(0.3)
        assert srv.engine.pool.checkedout() == 0
        t0 = time.monotonic()
        r = httpx.get(f"{srv.base}/api/auth/me",
                      headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=5)
        assert r.status_code == 200 and time.monotonic() - t0 < 1.0
        # the request's own session closes just after its response: allow it a moment
        for _ in range(50):
            if srv.engine.pool.checkedout() == 0:
                break
            time.sleep(0.02)
        assert srv.engine.pool.checkedout() == 0
    finally:
        for s in streams:
            s.close()


def test_logout_ends_a_real_stream_with_hub_bye(live_server, monkeypatch):
    import httpx

    monkeypatch.setattr(live, "RECHECK_SEC", 0.2)
    _uid, username = _seed_user(live_server, "viewer")
    tok = _login_http(live_server, username)
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    s = SseClient(live_server.port, tok["access_token"], str(uuid.uuid4()))
    try:
        hello = s.wait_for("hub.hello", 5)
        assert hello and hello["data"]["client_id"]
        assert httpx.post(f"{live_server.base}/api/auth/logout", headers=h, json={}).status_code == 204
        assert s.bye_reason(8) == "session_ended"
        assert s.ended.wait(5)
    finally:
        s.close()


def test_a_real_stream_closes_at_token_exp_and_a_fresh_token_reconnects(live_server):
    _uid, username = _seed_user(live_server, "viewer")
    tok = _login_http(live_server, username)
    claims = jwt.decode(tok["access_token"], options={"verify_signature": False})
    short = jwt.encode({**claims, "exp": int(time.time()) + 2}, settings.jwt_secret, algorithm="HS256")
    s = SseClient(live_server.port, short, str(uuid.uuid4()))
    try:
        assert s.wait_for("hub.hello", 5)
        assert s.bye_reason(8) == "token_expired"
    finally:
        s.close()
    again = SseClient(live_server.port, tok["access_token"], str(uuid.uuid4()))
    try:
        assert again.status == 200 and again.wait_for("hub.hello", 5)
    finally:
        again.close()


def test_seventh_stream_closes_the_users_own_oldest_never_another_users(live_server):
    _a, name_a = _seed_user(live_server, "ann")
    _b, name_b = _seed_user(live_server, "ben")
    ta, tb = _login_http(live_server, name_a), _login_http(live_server, name_b)
    ben = SseClient(live_server.port, tb["access_token"], str(uuid.uuid4()))
    mine = [SseClient(live_server.port, ta["access_token"], str(uuid.uuid4())) for _ in range(7)]
    try:
        assert mine[0].bye_reason(5) == "replaced"
        assert all(s.status == 200 for s in mine)
        time.sleep(0.2)
        assert all("hub.bye" not in s.types() for s in mine[1:])
        assert "hub.bye" not in ben.types()
    finally:
        for s in mine + [ben]:
            s.close()


def test_global_stream_cap_answers_429_with_retry_after(live_server):
    import httpx

    live_hub.hub.max_total = 2
    _a, name_a = _seed_user(live_server, "ann")
    ta = _login_http(live_server, name_a)
    ok = [SseClient(live_server.port, ta["access_token"], str(uuid.uuid4())) for _ in range(2)]
    try:
        _b, name_b = _seed_user(live_server, "ben")
        tb = _login_http(live_server, name_b)
        r = httpx.get(f"{live_server.base}/api/live",
                      headers={"Authorization": f"Bearer {tb['access_token']}"}, timeout=5)
        assert r.status_code == 429 and r.headers["retry-after"] == "5"
        assert r.json() == {"detail": "too_many_streams"}
    finally:
        for s in ok:
            s.close()


def test_a_scheduler_event_still_reaches_a_real_subscriber(live_server):
    _a, name = _seed_user(live_server, "ann")
    tok = _login_http(live_server, name)
    s = SseClient(live_server.port, tok["access_token"], str(uuid.uuid4()))
    try:
        assert s.wait_for("hub.hello", 5)
        live_hub.publish("library.scan_finished", {"ok": True})        # what scheduler.py does
        got = s.wait_for("library.scan_finished", 5)
        assert got and got["data"] == {"ok": True}
    finally:
        s.close()


def test_post_live_command_is_gone_for_admin_and_member(live_server):
    import httpx

    for role in ("admin", "member"):
        _u, name = _seed_user(live_server, role, role)
        tok = _login_http(live_server, name)
        r = httpx.post(f"{live_server.base}/api/live/command",
                       headers={"Authorization": f"Bearer {tok['access_token']}"},
                       json={"type": "room.state", "data": {"x": 1}})
        assert r.status_code == 404, role
    assert httpx.post(f"{live_server.base}/api/live/command", json={}).status_code == 404


def test_no_registered_path_ends_in_live_command():
    paths = app.openapi()["paths"]
    assert not [p for p in paths if p.rstrip("/").endswith("/live/command")]
    assert "/api/live" in paths and "/api/time" in paths


def test_invalid_client_id_is_422(live_server):
    import httpx

    _u, name = _seed_user(live_server, "ann")
    tok = _login_http(live_server, name)
    r = httpx.get(f"{live_server.base}/api/live?client_id=not-a-uuid",
                  headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=5)
    assert r.status_code == 422



def test_a_stream_dropped_on_queue_overflow_ends_with_hub_bye(env):
    """Sentinel S1-1 / Checker S2. 300 events land before the stream reads any of
    them: the hub drops the subscriber. Its SSE loop must say `hub.bye overflow` and
    end (not idle on heartbeats), with no clock advance needed."""
    t = env.login(env.user)
    clock = FakeClock()

    async def scenario():
        ident = live_session.authenticate_stream(t.access)
        s = Stream(ident, clock)
        await asyncio.sleep(0.05)
        assert live_hub.hub.user_stream_count(ident.user_id) == 1
        for i in range(300):                    # one tick: the stream cannot read between them
            live_hub.hub.publish_event("x.y", {"i": i})
        await asyncio.sleep(0.2)
        ended = s.task.done()
        await s.finish()
        return s, ended, ident

    s, ended, ident = asyncio.run(scenario())
    assert s.bye == "overflow", s.types[-3:]
    assert ended, "the stream must end, not keep sending heartbeats"
    assert s.types[-1] == "hub.bye"
    assert live_hub.hub.user_stream_count(ident.user_id) == 0


def test_the_connect_time_is_taken_before_the_session_check(env, monkeypatch):
    """Sentinel N1 / Checker nit. S2 and S3 are both live heads (a refresh answered
    twice inside the grace). A single logout of S3 commits between the session check
    and the connect stamp: with the stamp taken AFTER the check, that revoke predates
    `connected_at` and the explicit-revoke check never sees it."""
    t1 = env.login(env.user)
    t2 = Tokens(env.refresh(t1.refresh).json())
    t3 = Tokens(env.refresh(t1.refresh).json())
    real = live_session.resolve_session_user

    def racing(db, token, **kw):
        resolved = real(db, token, **kw)
        time.sleep(0.01)
        out = env.c.post("/api/auth/logout", headers=t3.headers,
                         json={"refresh_token": t3.refresh})
        assert out.status_code == 204
        return resolved

    monkeypatch.setattr(live_session, "resolve_session_user", racing)
    ident = live_session.authenticate_stream(t2.access)
    monkeypatch.setattr(live_session, "resolve_session_user", real)
    assert live_session.recheck_stream(ident) == "session_ended"


def test_a_bad_token_with_a_bad_client_id_is_401_not_422(env):
    """Checker nit: authenticate first, validate the query after."""
    r = env.c.get("/api/live?client_id=not-a-uuid", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401, r.text
