"""Requests fix 1 (Checker FAIL e6859f0).

1. A request is `available` only when the *arr holds a file: a movie with hasFile, a series
   with at least one listed episode file. Metadata alone must not flip it, notify, or clear
   the stuck flag.
2. Approve and deny are one atomic transition out of `pending`: of two overlapping calls one
   wins, the other gets 409, and the *arr call and the notification follow only the winner.
   The overlap tests run two real requests on separate sessions and connections (a file
   SQLite database, or the suite's PostgreSQL through a second engine).
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api import requests as requests_api
from app.api.deps import current_user, get_db, require_admin
from app.config import settings
from app.main import app
from app.models.notification import Notification
from app.models.request import (
    KIND_MOVIE, KIND_SERIES, Request, STATUS_APPROVED, STATUS_AVAILABLE,
    STATUS_DENIED, STATUS_PENDING,
)
from app.models.user import User
from app.services import request_notifications, sync
from tests.api.test_requests_api import (  # noqa: F401  (api is a fixture)
    FakeArr, _make, _notes, _status, api,
)

WAIT = 10  # every wait is bounded so a hang fails the test instead of freezing the suite


# ---------------------------------------------------------------- 1. real availability
def _stuck_approved(api, kind=KIND_MOVIE, ext="603"):
    req = _make(api, api.member, kind, ext, status=STATUS_APPROVED)
    req.approved_at = datetime.now(timezone.utc) - timedelta(days=4)
    api.db.commit()
    return req


def _listed(api, req):
    api.as_(api.admin)
    return {r["id"]: r for r in api.c.get("/api/requests").json()}[str(req.id)]


def test_a_radarr_movie_without_a_file_does_not_make_the_request_available(api):
    req = _stuck_approved(api)
    sync._upsert_movie(
        api.db, {"id": 5, "title": "The Matrix", "year": 1999, "tmdbId": 603, "hasFile": False},
        sync.SyncStats(),
    )
    api.db.commit()
    assert _status(api.db, str(req.id)) == STATUS_APPROVED
    assert _notes(api.db, api.member) == []
    assert _listed(api, req)["stuck"] is True      # the stuck flag is not cleared


def test_a_radarr_movie_with_no_hasfile_key_is_not_available_either(api):
    req = _make(api, api.member, status=STATUS_APPROVED)
    sync._upsert_movie(
        api.db, {"id": 5, "title": "The Matrix", "year": 1999, "tmdbId": 603}, sync.SyncStats(),
    )
    api.db.commit()
    assert _status(api.db, str(req.id)) == STATUS_APPROVED


def test_a_radarr_movie_with_a_file_makes_the_request_available_and_notifies_once(api):
    req = _stuck_approved(api)
    payload = {"id": 5, "title": "The Matrix", "year": 1999, "tmdbId": 603, "hasFile": True}
    sync._upsert_movie(api.db, payload, sync.SyncStats())
    api.db.commit()
    sync._upsert_movie(api.db, payload, sync.SyncStats())   # the next pass
    api.db.commit()
    assert _status(api.db, str(req.id)) == STATUS_AVAILABLE
    (n,) = _notes(api.db, api.member)
    assert n.kind == "request_available"
    assert _listed(api, req)["stuck"] is False


class _Sonarr:
    """A Sonarr stand-in for `_sync_sonarr`: one series, the given episodes and files."""

    def __init__(self, episodes, files):
        self.episodes, self.files = episodes, files

    def list_series(self):
        return [{"id": 7, "title": "Fargo", "tvdbId": 269613}]

    def list_episodes(self, _id):
        return self.episodes

    def list_episode_files(self, _id):
        return self.files


def _ep(n, *, has_file, file_id=0):
    return {"id": 900 + n, "seasonNumber": 1, "episodeNumber": n, "title": f"E{n}",
            "hasFile": has_file, "episodeFileId": file_id}


def _run_series(api, episodes, files):
    sync._sync_sonarr(api.db, _Sonarr(episodes, files), sync.SyncStats())
    api.db.commit()


def test_a_sonarr_series_with_no_episode_files_does_not_make_the_request_available(api):
    req = _stuck_approved(api, KIND_SERIES, "269613")
    _run_series(api, [_ep(1, has_file=False), _ep(2, has_file=False)], [])
    assert _status(api.db, str(req.id)) == STATUS_APPROVED
    assert _notes(api.db, api.member) == []
    assert _listed(api, req)["stuck"] is True


def test_a_series_whose_episode_claims_a_file_sonarr_does_not_list_is_not_available(api):
    req = _make(api, api.member, KIND_SERIES, "269613", status=STATUS_APPROVED)
    _run_series(api, [_ep(1, has_file=True, file_id=55)], [])
    assert _status(api.db, str(req.id)) == STATUS_APPROVED


def test_a_sonarr_series_with_an_episode_file_makes_the_request_available(api):
    req = _stuck_approved(api, KIND_SERIES, "269613")
    _run_series(api, [_ep(1, has_file=True, file_id=55), _ep(2, has_file=False)],
                [{"id": 55, "path": "D:\\TV\\Fargo\\S01E01.mkv", "size": 1}])
    assert _status(api.db, str(req.id)) == STATUS_AVAILABLE
    (n,) = _notes(api.db, api.member)
    assert n.kind == "request_available"
    assert _listed(api, req)["stuck"] is False


def test_the_webhook_series_refresh_follows_the_same_rule(api, monkeypatch):
    class _Client(_Sonarr):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

        def get_series(self, _id):
            return self.list_series()[0]

    monkeypatch.setattr(sync, "SonarrClient", lambda *_a, **_k: bare)
    monkeypatch.setattr(sync.arr_settings, "configured", lambda _n: True)
    req = _make(api, api.member, KIND_SERIES, "269613", status=STATUS_APPROVED)
    bare = _Client([_ep(1, has_file=False)], [])
    sync.refresh_series(api.db, 7)
    api.db.commit()
    assert _status(api.db, str(req.id)) == STATUS_APPROVED
    bare = _Client([_ep(1, has_file=True, file_id=55)], [{"id": 55, "path": "D:\\TV\\F\\S01E01.mkv"}])
    sync.refresh_series(api.db, 7)
    api.db.commit()
    assert _status(api.db, str(req.id)) == STATUS_AVAILABLE


# ---------------------------------------------------------------- 2. approve / deny overlap
class GatedArr(FakeArr):
    """add_* parks inside the *arr call until the test releases it."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.gate = False

    def _add(self, ext, profile, root):
        if self.gate:
            self.entered.set()
            assert self.release.wait(WAIT), "test never released the *arr call"
        return super()._add(ext, profile, root)

    add_movie = _add
    add_series = _add


@pytest.fixture()
def race(engine, tmp_path, monkeypatch):
    """The real approve/deny endpoints, each request on its own session and connection."""
    from app.db import Base

    if engine.dialect.name == "postgresql":
        from tests.conftest import private_pg_engine, wipe_all_tables

        test_engine = private_pg_engine(engine, pool_size=5, max_overflow=5, pool_timeout=WAIT)
        wipe = lambda: wipe_all_tables(test_engine)  # noqa: E731
    else:
        test_engine = create_engine(
            f"sqlite:///{(tmp_path / 'race.db').as_posix()}",
            connect_args={"check_same_thread": False, "timeout": WAIT}, future=True,
        )
        Base.metadata.create_all(test_engine)
        wipe = lambda: None  # noqa: E731
    Session = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False, future=True)

    seed = Session()
    admin = User(id=uuid.uuid4(), username="boss", display_name="Boss", password_hash="x",
                 role="admin", is_active=True)
    member = User(id=uuid.uuid4(), username="mia", display_name="Mia", password_hash="x",
                  role="member", is_active=True)
    seed.add_all([admin, member])
    seed.commit()

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = lambda: admin
    app.dependency_overrides.pop(require_admin, None)
    radarr = GatedArr()
    monkeypatch.setattr(requests_api, "RadarrClient", radarr)
    monkeypatch.setattr(requests_api, "SonarrClient", FakeArr())
    for name, quality, root in (("radarr", 4, "D:\\Movies"), ("sonarr", 7, "D:\\TV")):
        monkeypatch.setattr(settings, f"{name}_api_key", "k")
        monkeypatch.setattr(settings, f"{name}_url", f"http://{name}.test")
        monkeypatch.setattr(settings, f"{name}_quality_profile_id", quality)
        monkeypatch.setattr(settings, f"{name}_root_folder", root)

    def make(status=STATUS_PENDING, kind=KIND_MOVIE, ext="603"):
        s = Session()
        r = Request(user_id=member.id, kind=kind, external_id=ext, title="The Matrix",
                    status=status)
        s.add(r)
        s.commit()
        rid = r.id
        s.close()
        return rid

    def state(rid):
        s = Session()
        try:
            row = s.get(Request, rid)
            notes = s.scalars(select(Notification).where(Notification.user_id == member.id)).all()
            return row.status, row.approved_at, row.resolved_at, [n.kind for n in notes]
        finally:
            s.close()

    try:
        c = TestClient(app)
        yield type("Race", (), dict(c=c, make=make, state=state, radarr=radarr))
    finally:
        c.close()
        app.dependency_overrides.clear()
        seed.close()
        wipe()
        test_engine.dispose()


def _in_thread(results, key, fn):
    t = threading.Thread(target=lambda: results.__setitem__(key, fn()), daemon=True)
    t.start()
    return t


def test_a_deny_that_arrives_while_the_arr_add_is_in_flight_gets_409_and_notifies_nobody(race):
    rid = race.make()
    race.radarr.gate = True
    res: dict = {}
    approve = _in_thread(res, "approve", lambda: race.c.post(f"/api/requests/{rid}/approve"))
    assert race.radarr.entered.wait(WAIT)            # approve holds the claim, inside the *arr
    deny = _in_thread(res, "deny", lambda: race.c.post(f"/api/requests/{rid}/deny", json={"note": "no"}))
    deny.join(0.5)                                   # the deny is really overlapping (blocked or refused)
    race.radarr.release.set()
    approve.join(WAIT)
    deny.join(WAIT)
    assert not approve.is_alive() and not deny.is_alive()
    assert res["approve"].status_code == 200
    assert res["deny"].status_code == 409
    assert res["deny"].json()["detail"].startswith("request_not_pending")
    status, approved_at, _resolved, kinds = race.state(rid)
    assert status == STATUS_APPROVED and approved_at is not None
    assert kinds == []                               # no "denied" notice for a title that is coming
    assert race.radarr.added == [(603, 4, "D:\\Movies")]


def test_an_approve_that_arrives_while_a_deny_is_in_flight_gets_409_and_never_reaches_the_arr(race, monkeypatch):
    rid = race.make()
    entered, release = threading.Event(), threading.Event()
    real = request_notifications.notify_denied

    def slow_notify(db, req, note):
        entered.set()
        assert release.wait(WAIT), "test never released the deny"
        return real(db, req, note)

    monkeypatch.setattr(requests_api.notifications, "notify_denied", slow_notify)
    res: dict = {}
    deny = _in_thread(res, "deny", lambda: race.c.post(f"/api/requests/{rid}/deny", json={"note": "no"}))
    assert entered.wait(WAIT)                        # deny holds the claim, mid-notification
    approve = _in_thread(res, "approve", lambda: race.c.post(f"/api/requests/{rid}/approve"))
    approve.join(0.5)
    release.set()
    deny.join(WAIT)
    approve.join(WAIT)
    assert not approve.is_alive() and not deny.is_alive()
    assert res["deny"].status_code == 200
    assert res["approve"].status_code == 409
    status, approved_at, resolved_at, kinds = race.state(rid)
    assert status == STATUS_DENIED and approved_at is None and resolved_at is not None
    assert kinds == ["request_denied"]               # exactly one notice
    assert race.radarr.added == []                   # never added to the *arr


def test_two_denies_at_once_notify_once(race, monkeypatch):
    rid = race.make()
    entered, release = threading.Event(), threading.Event()
    real = request_notifications.notify_denied

    def slow_notify(db, req, note):
        entered.set()
        assert release.wait(WAIT)
        return real(db, req, note)

    monkeypatch.setattr(requests_api.notifications, "notify_denied", slow_notify)
    res: dict = {}
    first = _in_thread(res, "a", lambda: race.c.post(f"/api/requests/{rid}/deny", json={}))
    assert entered.wait(WAIT)
    second = _in_thread(res, "b", lambda: race.c.post(f"/api/requests/{rid}/deny", json={}))
    second.join(0.5)
    release.set()
    first.join(WAIT)
    second.join(WAIT)
    assert sorted(r.status_code for r in res.values()) == [200, 409]
    assert race.state(rid)[3] == ["request_denied"]


def test_two_approves_at_once_add_to_the_arr_once(race):
    rid = race.make()
    race.radarr.gate = True
    res: dict = {}
    first = _in_thread(res, "a", lambda: race.c.post(f"/api/requests/{rid}/approve"))
    assert race.radarr.entered.wait(WAIT)
    second = _in_thread(res, "b", lambda: race.c.post(f"/api/requests/{rid}/approve"))
    second.join(0.5)
    race.radarr.release.set()
    first.join(WAIT)
    second.join(WAIT)
    assert sorted(r.status_code for r in res.values()) == [200, 409]
    assert race.radarr.added == [(603, 4, "D:\\Movies")]


def test_an_arr_failure_releases_the_claim_so_a_deny_can_follow(race):
    rid = race.make()
    race.radarr.fail = "connection refused"
    assert race.c.post(f"/api/requests/{rid}/approve").status_code == 502
    assert race.state(rid)[0] == STATUS_PENDING and race.state(rid)[1] is None
    race.radarr.fail = None
    assert race.c.post(f"/api/requests/{rid}/deny", json={}).status_code == 200
    assert race.state(rid)[0] == STATUS_DENIED


@pytest.mark.parametrize("status", [STATUS_APPROVED, STATUS_AVAILABLE, STATUS_DENIED])
def test_approve_and_deny_of_a_settled_request_are_409_and_change_nothing(race, status):
    rid = race.make(status)
    assert race.c.post(f"/api/requests/{rid}/approve").status_code == 409
    assert race.c.post(f"/api/requests/{rid}/deny", json={}).status_code == 409
    assert race.state(rid)[0] == status and race.state(rid)[3] == []
    assert race.radarr.added == []


def test_a_missing_request_is_404(race):
    ghost = uuid.uuid4()
    assert race.c.post(f"/api/requests/{ghost}/approve").status_code == 404
    assert race.c.post(f"/api/requests/{ghost}/deny", json={}).status_code == 404
