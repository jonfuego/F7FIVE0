"""A real HTTP server for the live-channel tests, and a small SSE client.

Starlette's TestClient returns a streaming response only when it has ended, so the
tests that need an OPEN stream (pool pressure, revocation through the real route,
the chunked-body cap) run the real app under uvicorn on a loopback port, with its
own connection pool. Not collected as tests."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from typing import Optional

import pytest

from app.api.deps import get_db


class SseClient:
    """One open /api/live stream read by a background thread."""

    def __init__(self, port: int, token: str, client_id: Optional[str] = None) -> None:
        self.port = port
        self.events: list[dict] = []
        self.status: Optional[int] = None
        self.ended = threading.Event()
        self._lock = threading.Lock()
        path = "/api/live" + (f"?client_id={client_id}" if client_id else "")
        self._conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        self._conn.request("GET", path, headers={"Authorization": f"Bearer {token}"})
        self._resp = self._conn.getresponse()
        self.status = self._resp.status
        self.body_if_error = b""
        if self.status != 200:
            self.body_if_error = self._resp.read()
            self.ended.set()
            return
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        try:
            event_type = None
            while True:
                line = self._resp.fp.readline()
                if not line:
                    break
                line = line.decode("utf-8").rstrip("\r\n")
                if line.startswith("event:"):
                    event_type = line[6:].strip()
                elif line.startswith("data:") and event_type:
                    with self._lock:
                        self.events.append(json.loads(line[5:].strip()))
                    event_type = None
        except Exception:
            pass
        finally:
            self.ended.set()

    def types(self) -> list[str]:
        with self._lock:
            return [e["type"] for e in self.events]

    def wait_for(self, type_: str, timeout: float = 10.0) -> Optional[dict]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                for e in self.events:
                    if e["type"] == type_:
                        return e
            if self.ended.is_set():
                break
            time.sleep(0.02)
        with self._lock:
            return next((e for e in self.events if e["type"] == type_), None)

    def bye_reason(self, timeout: float = 10.0) -> Optional[str]:
        e = self.wait_for("hub.bye", timeout)
        return e["data"]["reason"] if e else None

    def close(self) -> None:
        # shut the socket first: close() alone waits for the reader thread's lock
        # on the buffered file, which can be a whole heartbeat away
        try:
            if self._conn.sock is not None:
                self._conn.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self._conn.close()
        except Exception:
            pass


class LiveServer:
    def __init__(self, port: int, factory, engine) -> None:
        self.port, self.factory, self.engine = port, factory, engine
        self.base = f"http://127.0.0.1:{port}"

    def session(self):
        return self.factory()


def _make_engine(engine, tmp_path, *, pool_size=25, max_overflow=10, pool_timeout=10):
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import QueuePool

    from app.db import Base

    if engine.dialect.name == "postgresql":
        from tests.conftest import private_pg_engine

        return private_pg_engine(engine, pool_size=pool_size, max_overflow=max_overflow,
                                 pool_timeout=pool_timeout)
    eng = create_engine(
        f"sqlite:///{(tmp_path / 'live.db').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=QueuePool, pool_size=pool_size, max_overflow=max_overflow,
        pool_timeout=pool_timeout, future=True,
    )

    @event.listens_for(eng, "connect")
    def _fk(dbapi, _rec):
        cur = dbapi.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    return eng


def _serve(eng, monkeypatch):
    import uvicorn
    from sqlalchemy.orm import sessionmaker

    import app.db as app_db
    from app.main import app

    factory = sessionmaker(bind=eng, autoflush=False, autocommit=False,
                           expire_on_commit=False, future=True)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    monkeypatch.setattr(app_db, "engine", eng)

    def _db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    cfg = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="error",
                         timeout_graceful_shutdown=1,
                         access_log=False)
    server = uvicorn.Server(cfg)
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started and server.servers:
            break
        time.sleep(0.02)
    assert server.started, "uvicorn did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, factory, port, app


@pytest.fixture()
def live_server(engine, tmp_path, monkeypatch):
    eng = _make_engine(engine, tmp_path)
    server, thread, factory, port, app = _serve(eng, monkeypatch)
    yield LiveServer(port, factory, eng)
    server.should_exit = True
    thread.join(10)
    app.dependency_overrides.clear()
    if engine.dialect.name == "postgresql":
        from tests.conftest import wipe_all_tables

        wipe_all_tables(eng)
    eng.dispose()


@pytest.fixture()
def small_pool_server(engine, tmp_path, monkeypatch):
    """The same server on a pool of 2 connections, no overflow, a 1 s checkout
    timeout: more open streams than the pool holds must not starve a request."""
    eng = _make_engine(engine, tmp_path, pool_size=2, max_overflow=0, pool_timeout=1)
    server, thread, factory, port, app = _serve(eng, monkeypatch)
    yield LiveServer(port, factory, eng)
    server.should_exit = True
    thread.join(10)
    app.dependency_overrides.clear()
    if engine.dialect.name == "postgresql":
        from tests.conftest import wipe_all_tables

        wipe_all_tables(eng)
    eng.dispose()
