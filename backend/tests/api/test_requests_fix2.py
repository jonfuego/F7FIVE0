"""Requests fix 2 (follow-ups to the Checker PASS and Sentinel CLEAR at 7187934).

1. The *arr add has a TOTAL deadline across both calls (lookup, then add), and a second admin
   gets a quick 409 `request_busy` instead of waiting on the claim's row lock.
2. An add that succeeded in the *arr but whose approval was never saved is not a dead end:
   "already in the *arr" counts as success on re-approve.
3. A bad JSON body is a 4xx, never a 500 (the web routes parse it themselves: see
   frontend/lib/requests.test.ts).
4. A poster URL a member supplied is never handed back unless it is on the trusted
   metadata hosts, so no admin's browser loads an arbitrary URL.
"""
from __future__ import annotations

import socket
import threading
import time
import uuid

import pytest
from sqlalchemy.exc import OperationalError

from app.api import requests as requests_api
from app.config import settings
from app.models.request import (
    KIND_MOVIE, KIND_SERIES, Request, STATUS_APPROVED, STATUS_PENDING,
)
from app.services.arr._base import ArrAuthError, ArrClientError, ArrUnreachableError
from app.services.arr.radarr import RadarrClient
from app.services.arr.sonarr import SonarrClient
from tests.api.test_requests_api import (  # noqa: F401  (api is a fixture)
    FakeArr, _make, _status, api,
)
from tests.api.test_requests_fix1 import (  # noqa: F401  (race is a fixture)
    GatedArr, WAIT, _in_thread, race,
)

CRLF = bytes((13, 10))


# ---------------------------------------------------------------- 1a. total deadline
class DripServer:
    """A real TCP server that answers one byte at a time, forever: every read gets data
    before the per-read timeout, so only a TOTAL deadline can end the call.

    lookup_headers: the GET never finishes its header block.
    lookup_body:    the GET's body is announced as 1 MB and fed a byte at a time.
    post_body:      the GET (lookup) answers at once; the POST's body drips.
    """

    LOOKUP = b'[{"title": "The Matrix", "tmdbId": 603, "tvdbId": 603}]'

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.stop = threading.Event()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.threads: list[threading.Thread] = []
        self.accepter = threading.Thread(target=self._accept, daemon=True)
        self.accepter.start()

    def _accept(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            t = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            t.start()
            self.threads.append(t)

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(2)
            data = b""
            while CRLF * 2 not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            head, _, rest = data.partition(CRLF * 2)
            method = head.split(b" ", 1)[0].decode()
            length = 0
            for line in head.split(CRLF)[1:]:
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            while len(rest) < length:
                rest += conn.recv(4096)
            if method == "GET" and self.mode == "post_body":
                conn.sendall(
                    b"HTTP/1.1 200 OK" + CRLF + b"Content-Type: application/json" + CRLF
                    + b"Content-Length: " + str(len(self.LOOKUP)).encode() + CRLF * 2 + self.LOOKUP)
                return
            if self.mode == "lookup_headers":
                self._drip(conn, b"HTTP/1.1 200 OK" + CRLF + b"X-Pad: ", b"a")
            else:
                conn.sendall(
                    b"HTTP/1.1 200 OK" + CRLF + b"Content-Type: application/json" + CRLF
                    + b"Content-Length: 1000000" + CRLF * 2)
                self._drip(conn, b"", b" ")
        except OSError:
            pass
        finally:
            conn.close()

    def _drip(self, conn: socket.socket, first: bytes, byte: bytes) -> None:
        if first:
            conn.sendall(first)
        while not self.stop.is_set():
            conn.sendall(byte)
            time.sleep(0.05)

    def close(self) -> None:
        self.stop.set()
        self.sock.close()
        self.accepter.join(2)


@pytest.mark.parametrize("kind,mode", [
    (KIND_MOVIE, "lookup_headers"),
    (KIND_MOVIE, "lookup_body"),
    (KIND_MOVIE, "post_body"),
    (KIND_SERIES, "lookup_body"),
    (KIND_SERIES, "post_body"),
])
def test_an_arr_that_drips_bytes_forever_gets_502_inside_the_total_deadline(race, monkeypatch, kind, mode):
    name = "radarr" if kind == KIND_MOVIE else "sonarr"
    drip = DripServer(mode)
    try:
        monkeypatch.setattr(requests_api, "RadarrClient", RadarrClient)
        monkeypatch.setattr(requests_api, "SonarrClient", SonarrClient)
        monkeypatch.setattr(settings, f"{name}_url", drip.url)
        monkeypatch.setattr(requests_api, "ADD_TOTAL_TIMEOUT", 1.0, raising=False)
        rid = race.make(kind=kind, ext="603")
        res: dict = {}
        started = time.monotonic()
        t = _in_thread(res, "approve", lambda: race.c.post(f"/api/requests/{rid}/approve"))
        t.join(6)
        assert not t.is_alive(), "approve is still waiting on a drip-fed *arr after 6 s"
        assert time.monotonic() - started < 5
        assert res["approve"].status_code == 502
        assert res["approve"].json()["detail"] == "arr_add_failed"
        status, approved_at, _resolved, kinds = race.state(rid)
        assert status == STATUS_PENDING and approved_at is None and kinds == []
    finally:
        drip.close()


def test_the_total_deadline_spans_both_calls_not_each(monkeypatch):
    """Lookup takes 0.6 s, the add 0.6 s: each is inside a 1 s budget, the pair is not."""
    import httpx
    from app.services.arr import _base

    def handler(request: httpx.Request) -> httpx.Response:
        time.sleep(0.6)
        return httpx.Response(200, json=[{"title": "x", "tmdbId": 1}] if request.method == "GET" else {"id": 1})

    real = httpx.Client
    monkeypatch.setattr(_base.httpx, "Client",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    with RadarrClient("http://arr.test", "k", total_timeout=1.0) as rc:
        with pytest.raises(ArrUnreachableError):
            rc.add_movie(1, 4, "D:/Movies")
    with RadarrClient("http://arr.test", "k", total_timeout=5.0) as rc:
        assert rc.add_movie(1, 4, "D:/Movies") == {"id": 1}      # a roomy budget still works
    with RadarrClient("http://arr.test", "k") as rc:             # no budget: behaviour unchanged
        assert rc.add_movie(1, 4, "D:/Movies") == {"id": 1}


def test_every_httpx_limit_is_capped_at_the_time_left_so_a_slow_connect_cannot_send_late(monkeypatch):
    """A connect still pending at the deadline must fail by itself: closing the client cannot
    stop it, and once it connects the helper thread would send the add after the 502."""
    import httpx
    from app.services.arr import _base

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.extensions["timeout"]))
        return httpx.Response(200, json=[{"title": "x", "tmdbId": 1}] if request.method == "GET" else {"id": 1})

    real = httpx.Client
    monkeypatch.setattr(_base.httpx, "Client",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    with RadarrClient("http://arr.test", "k", total_timeout=2.0) as rc:
        rc.add_movie(1, 4, "D:/Movies")
    assert len(seen) == 2
    for limits in seen:
        assert all(v is not None and v <= 2.0 for v in limits.values()), limits
    assert seen[1]["connect"] <= seen[0]["connect"]            # the budget only shrinks
    with RadarrClient("http://arr.test", "k") as rc:             # no budget: the usual 20 s
        rc.add_movie(1, 4, "D:/Movies")
    assert seen[-1]["connect"] == 20.0


# ---------------------------------------------------------------- 1b. short lock wait
@pytest.mark.parametrize("second", ["approve", "deny"])
def test_a_second_admin_gets_a_quick_409_busy_while_the_first_add_is_in_flight(race, monkeypatch, second):
    monkeypatch.setattr(requests_api, "CLAIM_LOCK_WAIT", 0.3, raising=False)
    rid = race.make()
    race.radarr.gate = True
    res: dict = {}
    first = _in_thread(res, "first", lambda: race.c.post(f"/api/requests/{rid}/approve"))
    try:
        assert race.radarr.entered.wait(WAIT)             # the first holds the claim, inside the *arr
        started = time.monotonic()
        other = _in_thread(
            res, "second",
            lambda: race.c.post(f"/api/requests/{rid}/{second}", json={"note": "no"}),
        )
        other.join(4)
        assert not other.is_alive(), "the second admin is hanging on the lock"
        assert time.monotonic() - started < 4
        assert res["second"].status_code == 409
        assert res["second"].json()["detail"] == "request_busy"
    finally:
        race.radarr.release.set()
    first.join(WAIT)
    assert not first.is_alive()
    assert res["first"].status_code == 200
    status, approved_at, _resolved, kinds = race.state(rid)
    assert status == STATUS_APPROVED and approved_at is not None
    assert kinds == []                                    # the busy admin sent nobody a notice
    assert race.radarr.added == [(603, 4, "D:\\Movies")]


# ---------------------------------------------------------------- 2. re-approve after a lost save
class DupArr(FakeArr):
    """Like the real *arr: it keeps what it was given, and a second add is a 400."""

    def __init__(self) -> None:
        super().__init__()
        self.finds = 0
        self.add_error: Exception | None = None

    def _add(self, ext, profile, root):
        if self.add_error is not None:
            raise self.add_error
        if ext in self.library:
            raise ArrClientError("POST movie returned 400: This movie has already been added",
                                 status_code=400)
        self.library[ext] = {"id": 5}
        return super()._add(ext, profile, root)

    add_movie = _add
    add_series = _add

    def _find(self, ext):
        self.finds += 1
        return super()._find(ext)

    find_movie = _find
    find_series = _find


def _use(api, kind):
    arr = DupArr()
    api.monkeypatch.setattr(requests_api, "RadarrClient" if kind == KIND_MOVIE else "SonarrClient", arr)
    return arr


def _fail_next_commit(api):
    real = api.db.commit
    state = {"left": 1}

    def commit():
        if state["left"]:
            state["left"] -= 1
            raise OperationalError("COMMIT", {}, Exception("server closed the connection"))
        return real()

    api.monkeypatch.setattr(api.db, "commit", commit)


@pytest.mark.parametrize("kind,ext", [(KIND_MOVIE, "603"), (KIND_SERIES, "269613")])
def test_re_approve_after_the_arr_add_succeeded_but_the_save_failed_goes_through(api, kind, ext):
    arr = _use(api, kind)
    req = _make(api, api.member, kind, ext)
    api.as_(api.admin)
    _fail_next_commit(api)
    with pytest.raises(OperationalError):
        api.c.post(f"/api/requests/{req.id}/approve")      # the *arr took it; the save was lost
    api.db.rollback()                                      # the request's session is closed
    assert _status(api.db, str(req.id)) == STATUS_PENDING
    assert len(arr.added) == 1
    again = api.c.post(f"/api/requests/{req.id}/approve")  # the admin tries again
    assert again.status_code == 200, again.text
    assert again.json()["status"] == STATUS_APPROVED and again.json()["approved_at"] is not None
    assert _status(api.db, str(req.id)) == STATUS_APPROVED
    assert len(arr.added) == 1                             # nothing was added a second time


def test_a_title_the_arr_already_holds_approves_without_an_error(api):
    arr = _use(api, KIND_MOVIE)
    arr.library[603] = {"id": 9}                           # an admin added it by hand
    req = _make(api, api.member)
    api.as_(api.admin)
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 200 and r.json()["status"] == STATUS_APPROVED
    assert _status(api.db, str(req.id)) == STATUS_APPROVED


def test_an_add_that_fails_and_is_not_in_the_arr_is_still_a_502_and_stays_pending(api):
    arr = _use(api, KIND_MOVIE)
    arr.add_error = ArrClientError("POST movie returned 500: boom", status_code=500)
    req = _make(api, api.member)
    api.as_(api.admin)
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 502 and r.json()["detail"] == "arr_add_failed"
    assert _status(api.db, str(req.id)) == STATUS_PENDING


def test_if_the_arr_cannot_confirm_the_title_the_error_stands(api):
    arr = _use(api, KIND_MOVIE)
    arr.add_error = ArrClientError("POST movie returned 400: already been added", status_code=400)
    arr.fail = "list failed"                               # find_movie raises too
    req = _make(api, api.member)
    api.as_(api.admin)
    assert api.c.post(f"/api/requests/{req.id}/approve").status_code == 502
    assert _status(api.db, str(req.id)) == STATUS_PENDING


@pytest.mark.parametrize("error", [
    ArrUnreachableError("radarr POST movie failed: timed out"),
    ArrAuthError("radarr rejected API key (401)", status_code=401),
])
def test_a_down_or_rejecting_arr_is_never_read_as_already_added(api, error):
    arr = _use(api, KIND_MOVIE)
    arr.library[603] = {"id": 9}                           # even if it did hold the title
    arr.add_error = error
    req = _make(api, api.member)
    api.as_(api.admin)
    assert api.c.post(f"/api/requests/{req.id}/approve").status_code == 502
    assert _status(api.db, str(req.id)) == STATUS_PENDING
    assert arr.finds == 0


def test_an_admins_own_request_also_recovers_when_the_title_is_already_in_the_arr(api):
    arr = _use(api, KIND_MOVIE)
    arr.library[603] = {"id": 9}
    api.as_(api.admin)
    r = api.c.post("/api/requests", json={"kind": "movie", "external_id": "603", "title": "The Matrix"})
    assert r.status_code == 201 and r.json()["status"] == STATUS_APPROVED


# ---------------------------------------------------------------- 3. bad JSON is never a 500
@pytest.mark.parametrize("path", ["/api/requests", "/api/requests/00000000-0000-0000-0000-000000000000/deny"])
def test_a_bad_json_body_is_a_4xx(api, path):
    api.as_(api.admin)
    r = api.c.post(path, content=b"{not json", headers={"content-type": "application/json"})
    assert 400 <= r.status_code < 500


# ---------------------------------------------------------------- 4. poster art only from trusted hosts
TRUSTED = [
    "https://image.tmdb.org/t/p/w500/abc123.jpg",
    "https://artworks.thetvdb.com/banners/posters/269613-1.jpg",
    "https://IMAGE.TMDB.ORG/t/p/original/x.jpg",
]
UNTRUSTED = [
    "https://evil.example/poster.png",
    "http://image.tmdb.org/t/p/w500/abc.jpg",                 # not https
    "https://image.tmdb.org.evil.example/x.jpg",              # trusted name as a prefix
    "https://evil.example/image.tmdb.org/x.jpg",              # trusted name in the path
    "https://evil.example/?u=https://image.tmdb.org/x.jpg",
    "https://image.tmdb.org@evil.example/x.jpg",              # trusted name as userinfo
    "https://evil.example@image.tmdb.org/x.jpg",
    "https://image.tmdb.org:8443/x.jpg",
    "https://image.tmdb.org" + chr(92) + "@evil.example/x.jpg",
    "//image.tmdb.org/x.jpg",
    "/MediaCover/1/poster.jpg",
    "javascript:alert(1)",
    "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
    "https://image.tmdb.org/x.jpg" + chr(10) + "https://evil.example/",
    " https://image.tmdb.org/x.jpg",
    "",
]


def _trusted(url):
    from app.services.poster_url import trusted_poster_url   # imported here: new module

    return trusted_poster_url(url)


@pytest.mark.parametrize("url", TRUSTED)
def test_trusted_hosts_pass_through(url):
    assert _trusted(url) == url


@pytest.mark.parametrize("url", UNTRUSTED)
def test_everything_else_is_dropped(url):
    assert _trusted(url) is None


def test_none_stays_none():
    assert _trusted(None) is None


def test_a_member_supplied_poster_url_is_not_stored_or_returned_unless_trusted(api):
    api.as_(api.member)
    body = {"kind": "movie", "external_id": "603", "title": "The Matrix",
            "poster_url": "https://evil.example/track.png"}
    r = api.c.post("/api/requests", json=body)
    assert r.status_code == 201 and r.json()["poster_url"] is None
    row = api.db.get(Request, uuid.UUID(r.json()["id"]))
    api.db.refresh(row)
    assert row.poster_url is None
    ok = api.c.post("/api/requests", json={**body, "external_id": "604", "title": "Reloaded",
                                           "poster_url": TRUSTED[0]})
    assert ok.status_code == 201 and ok.json()["poster_url"] == TRUSTED[0]


def test_an_old_row_with_an_untrusted_url_is_not_returned_to_the_admin_or_the_member(api):
    old = _make(api, api.member)
    old.poster_url = "https://evil.example/track.png"
    api.db.commit()
    api.as_(api.admin)
    (listed,) = api.c.get("/api/requests").json()
    assert listed["poster_url"] is None
    api.as_(api.member)
    (mine,) = api.c.get("/api/requests/mine").json()
    assert mine["poster_url"] is None
    old.poster_url = TRUSTED[1]
    api.db.commit()
    (mine,) = api.c.get("/api/requests/mine").json()
    assert mine["poster_url"] == TRUSTED[1]
