"""Media requests API: create / dedupe / approve / deny / list / permissions, and
the sync flip to available. The *arr clients are replaced by fakes (no network)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.api import requests as requests_api
from app.api.deps import current_user, require_admin
from app.config import settings
from app.main import app
from app.models.request import (
    KIND_MOVIE, KIND_SERIES, Request, STATUS_APPROVED, STATUS_AVAILABLE,
    STATUS_DENIED, STATUS_PENDING,
)
from app.models.user import User
from app.services import sync
from app.services.arr._base import ArrClientError


class FakeArr:
    """Stands in for RadarrClient / SonarrClient: the module calls the class, so the
    instance is callable and returns itself."""

    def __init__(self) -> None:
        self.added: list[tuple] = []
        self.fail: str | None = None
        self.lookup: list[dict] = []

    def __call__(self, *_a, **_k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def _add(self, ext, profile, root):
        if self.fail:
            raise ArrClientError(self.fail)
        self.added.append((ext, profile, root))
        return {"id": 1}

    add_movie = _add
    add_series = _add

    def movie_lookup(self, _term):
        if self.fail:
            raise ArrClientError(self.fail)
        return self.lookup

    series_lookup = movie_lookup


def _user(db, name: str, role: str) -> User:
    u = User(id=uuid.uuid4(), username=name, display_name=name.title(),
             password_hash="x", role=role, is_active=True)
    db.add(u)
    db.commit()
    return u


@pytest.fixture()
def api(client, db_session, monkeypatch):
    """Real admin check (the shared `client` fixture overrides it): the caller is
    `api.as_(user)`. Radarr and Sonarr are configured and faked."""
    admin = app.dependency_overrides[current_user]()
    member = _user(db_session, "mia", "member")
    other = _user(db_session, "oli", "member")
    holder = SimpleNamespace(user=admin)
    app.dependency_overrides[current_user] = lambda: holder.user
    app.dependency_overrides.pop(require_admin, None)

    radarr, sonarr = FakeArr(), FakeArr()
    monkeypatch.setattr(requests_api, "RadarrClient", radarr)
    monkeypatch.setattr(requests_api, "SonarrClient", sonarr)
    for app_name, quality, root in (("radarr", 4, "D:\\Movies"), ("sonarr", 7, "D:\\TV")):
        monkeypatch.setattr(settings, f"{app_name}_api_key", "k")
        monkeypatch.setattr(settings, f"{app_name}_url", f"http://{app_name}.test")
        monkeypatch.setattr(settings, f"{app_name}_quality_profile_id", quality)
        monkeypatch.setattr(settings, f"{app_name}_root_folder", root)

    def as_(user):
        holder.user = user

    return SimpleNamespace(
        c=client, db=db_session, admin=admin, member=member, other=other,
        radarr=radarr, sonarr=sonarr, as_=as_, monkeypatch=monkeypatch,
    )


def _body(kind=KIND_MOVIE, ext="603", title="The Matrix", year=1999):
    return {"kind": kind, "external_id": ext, "title": title, "year": year}


def _rows(db, **where):
    db.expire_all()
    return db.scalars(select(Request).filter_by(**where)).all()


def _status(db, rid) -> str:
    db.expire_all()
    return db.get(Request, uuid.UUID(rid)).status


def _make(api, user, kind=KIND_MOVIE, ext="603", status=STATUS_PENDING, title="The Matrix"):
    r = Request(user_id=user.id, kind=kind, external_id=ext, title=title, status=status)
    api.db.add(r)
    api.db.commit()
    return r


# ---------------------------------------------------------------- create / dedupe
def test_member_creates_a_pending_request_and_sees_it_in_mine(api):
    api.as_(api.member)
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 201
    assert r.json()["status"] == STATUS_PENDING
    mine = api.c.get("/api/requests/mine").json()
    assert [x["title"] for x in mine] == ["The Matrix"]
    assert api.radarr.added == []


def test_a_second_request_for_the_same_title_is_409_for_anyone(api):
    api.as_(api.member)
    assert api.c.post("/api/requests", json=_body()).status_code == 201
    again = api.c.post("/api/requests", json=_body())
    assert again.status_code == 409 and again.json()["detail"] == "already_requested"
    api.as_(api.other)
    assert api.c.post("/api/requests", json=_body()).status_code == 409
    assert len(_rows(api.db, external_id="603")) == 1


def test_same_external_id_in_another_kind_is_not_a_duplicate(api):
    api.as_(api.member)
    assert api.c.post("/api/requests", json=_body(KIND_MOVIE, "603")).status_code == 201
    assert api.c.post("/api/requests", json=_body(KIND_SERIES, "603", "Show")).status_code == 201


def test_losing_the_insert_race_is_a_409_and_leaves_one_row(api):
    """The pre-check sees nothing (the other request commits after it), so the insert
    meets the partial unique index: a 409, one row, and a usable session after."""
    _make(api, api.other)
    api.as_(api.member)
    api.monkeypatch.setattr(api.db, "scalar", lambda *_a, **_k: None)  # the pre-check
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 409 and r.json()["detail"] == "already_requested"
    assert len(_rows(api.db, external_id="603")) == 1
    assert api.c.get("/api/requests/mine").status_code == 200


def test_create_is_409_requests_disabled_without_the_matching_arr_key(api):
    api.monkeypatch.setattr(settings, "radarr_api_key", "")
    api.as_(api.member)
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 409 and r.json()["detail"] == "requests_disabled"
    assert api.c.post("/api/requests", json=_body(KIND_SERIES, "81189", "BB")).status_code == 201


def test_bad_kind_is_rejected(api):
    api.as_(api.member)
    assert api.c.post("/api/requests", json=_body("music")).status_code == 422


# ---------------------------------------------------------------- approve
def test_approve_movie_adds_it_to_radarr_with_the_saved_profile_and_folder(api):
    req = _make(api, api.member)
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 200 and r.json()["status"] == STATUS_APPROVED
    assert api.radarr.added == [(603, 4, "D:\\Movies")]
    assert api.sonarr.added == []
    assert _status(api.db, str(req.id)) == STATUS_APPROVED


def test_approve_series_adds_it_to_sonarr(api):
    req = _make(api, api.member, KIND_SERIES, "81189", title="Breaking Bad")
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 200 and r.json()["status"] == STATUS_APPROVED
    assert api.sonarr.added == [(81189, 7, "D:\\TV")]
    assert api.radarr.added == []


@pytest.mark.parametrize("kind,ext,field", [
    (KIND_MOVIE, "603", "radarr_quality_profile_id"),
    (KIND_MOVIE, "603", "radarr_root_folder"),
    (KIND_SERIES, "81189", "sonarr_quality_profile_id"),
    (KIND_SERIES, "81189", "sonarr_root_folder"),
])
def test_approve_without_quality_profile_or_root_folder_is_422_and_stays_pending(
        api, kind, ext, field):
    api.monkeypatch.setattr(settings, field, 0 if field.endswith("_id") else "")
    req = _make(api, api.member, kind, ext)
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 422
    assert _status(api.db, str(req.id)) == STATUS_PENDING
    assert api.radarr.added == [] and api.sonarr.added == []


@pytest.mark.parametrize("kind,ext", [(KIND_MOVIE, "603"), (KIND_SERIES, "81189")])
def test_approve_when_the_arr_fails_is_502_and_the_status_is_unchanged(api, kind, ext):
    api.radarr.fail = api.sonarr.fail = "connection refused"
    req = _make(api, api.member, kind, ext)
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 502 and r.json()["detail"].startswith("arr_add_failed")
    assert _status(api.db, str(req.id)) == STATUS_PENDING


def test_approve_twice_or_unknown_id(api):
    req = _make(api, api.member)
    assert api.c.post(f"/api/requests/{req.id}/approve").status_code == 200
    again = api.c.post(f"/api/requests/{req.id}/approve")
    assert again.status_code == 409 and len(api.radarr.added) == 1
    assert api.c.post(f"/api/requests/{uuid.uuid4()}/approve").status_code == 404


# ---------------------------------------------------------------- deny / re-request
def test_deny_stamps_the_note_and_resolved_at(api):
    req = _make(api, api.member)
    r = api.c.post(f"/api/requests/{req.id}/deny", json={"note": "not now"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == STATUS_DENIED and body["note"] == "not now"
    assert body["resolved_at"] is not None
    assert api.radarr.added == []
    assert api.c.post(f"/api/requests/{uuid.uuid4()}/deny", json={}).status_code == 404


def test_a_denied_title_can_be_requested_again_and_the_old_row_stays_denied(api):
    old = _make(api, api.member)
    api.c.post(f"/api/requests/{old.id}/deny", json={})
    api.as_(api.other)
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 201 and r.json()["status"] == STATUS_PENDING
    assert _status(api.db, str(old.id)) == STATUS_DENIED
    assert len(_rows(api.db, external_id="603")) == 2
    # and the new one blocks a third while it is open
    assert api.c.post("/api/requests", json=_body()).status_code == 409


# ---------------------------------------------------------------- list filters
def test_admin_list_filters_by_status_and_carries_the_requester_name(api):
    _make(api, api.member, ext="1", status=STATUS_PENDING, title="A")
    _make(api, api.other, ext="2", status=STATUS_APPROVED, title="B")
    _make(api, api.member, ext="3", status=STATUS_DENIED, title="C")
    _make(api, api.other, ext="4", status=STATUS_AVAILABLE, title="D")
    everything = api.c.get("/api/requests").json()
    assert {x["title"] for x in everything} == {"A", "B", "C", "D"}
    by = {x["title"]: x["requested_by"] for x in everything}
    assert by == {"A": "Mia", "B": "Oli", "C": "Mia", "D": "Oli"}
    for status, title in ((STATUS_PENDING, "A"), (STATUS_APPROVED, "B"),
                          (STATUS_DENIED, "C"), (STATUS_AVAILABLE, "D")):
        got = api.c.get(f"/api/requests?status={status}").json()
        assert [x["title"] for x in got] == [title]
    assert api.c.get("/api/requests?status=bogus").status_code == 422


def test_mine_lists_only_my_own_requests(api):
    _make(api, api.member, ext="1", title="Mine")
    _make(api, api.other, ext="2", title="Theirs")
    api.as_(api.member)
    assert [x["title"] for x in api.c.get("/api/requests/mine").json()] == ["Mine"]


# ---------------------------------------------------------------- search
def test_search_marks_open_requests_and_library_titles_and_a_lookup_failure_is_502(api):
    from app.models.movie import Movie

    api.db.add(Movie(title="Heat", year=1995, tmdb_id=949))
    api.db.commit()
    _make(api, api.other, ext="603")
    api.radarr.lookup = [
        {"tmdbId": 603, "title": "The Matrix", "year": 1999},
        {"tmdbId": 949, "title": "Heat", "year": 1995},
        {"tmdbId": 11, "title": "Star Wars", "year": 1977},
        {"title": "No id"},
    ]
    api.as_(api.member)
    got = {x["external_id"]: x for x in api.c.get("/api/requests/search?q=x&kind=movie").json()}
    assert set(got) == {"603", "949", "11"}
    assert got["603"]["requested"] and not got["603"]["in_library"]
    assert got["949"]["in_library"] and not got["949"]["requested"]
    assert not got["11"]["requested"] and not got["11"]["in_library"]
    api.radarr.fail = "down"
    assert api.c.get("/api/requests/search?q=x&kind=movie").status_code == 502


# ---------------------------------------------------------------- permissions
def test_a_member_cannot_list_all_approve_or_deny(api):
    req = _make(api, api.other)
    api.as_(api.member)
    assert api.c.get("/api/requests").status_code == 403
    assert api.c.get("/api/requests?status=pending").status_code == 403
    assert api.c.post(f"/api/requests/{req.id}/approve").status_code == 403
    assert api.c.post(f"/api/requests/{req.id}/deny", json={}).status_code == 403
    assert _status(api.db, str(req.id)) == STATUS_PENDING
    assert api.radarr.added == []


# ---------------------------------------------------------------- sync flip
def test_the_sync_flips_only_approved_requests_for_that_item_to_available(api):
    approved = _make(api, api.member, ext="603", status=STATUS_APPROVED)
    pending = _make(api, api.member, ext="11", status=STATUS_PENDING)
    denied = _make(api, api.member, ext="949", status=STATUS_DENIED)
    series = _make(api, api.member, KIND_SERIES, "603", status=STATUS_APPROVED)

    sync._resolve_requests(api.db, KIND_MOVIE, 603)
    api.db.commit()
    api.db.expire_all()
    assert api.db.get(Request, approved.id).status == STATUS_AVAILABLE
    assert api.db.get(Request, approved.id).resolved_at is not None
    assert api.db.get(Request, pending.id).status == STATUS_PENDING
    assert api.db.get(Request, denied.id).status == STATUS_DENIED
    assert api.db.get(Request, series.id).status == STATUS_APPROVED  # other kind


def test_the_radarr_upsert_runs_the_flip(api):
    approved = _make(api, api.member, ext="603", status=STATUS_APPROVED)
    stats = sync.SyncStats()
    sync._upsert_movie(
        api.db,
        {"id": 5, "title": "The Matrix", "year": 1999, "tmdbId": 603, "hasFile": True},
        stats,
    )
    api.db.commit()
    assert _status(api.db, str(approved.id)) == STATUS_AVAILABLE
    assert api.db.scalar(select(func.count()).select_from(Request)) == 1


# ---------------------------------------------------------------- admin's own requests
def test_an_admins_own_movie_request_is_approved_and_added_to_radarr_at_once(api):
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 201 and r.json()["status"] == STATUS_APPROVED
    assert api.radarr.added == [(603, 4, "D:\Movies")]
    assert _status(api.db, r.json()["id"]) == STATUS_APPROVED


def test_an_admins_own_series_request_is_added_to_sonarr(api):
    r = api.c.post("/api/requests", json=_body(KIND_SERIES, "81189", "Breaking Bad"))
    assert r.status_code == 201 and r.json()["status"] == STATUS_APPROVED
    assert api.sonarr.added == [(81189, 7, "D:\TV")]
    assert api.radarr.added == []


def test_an_admin_request_the_arr_refuses_returns_the_error_and_stays_pending(api):
    api.radarr.fail = "connection refused"
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 502 and r.json()["detail"].startswith("arr_add_failed")
    rows = _rows(api.db, external_id="603")
    assert len(rows) == 1 and rows[0].status == STATUS_PENDING
    assert api.radarr.added == []
    # still pending, so the admin can approve it once the arr is back
    api.radarr.fail = None
    ok = api.c.post(f"/api/requests/{rows[0].id}/approve")
    assert ok.status_code == 200 and api.radarr.added == [(603, 4, "D:\Movies")]


@pytest.mark.parametrize("field,value", [
    ("radarr_quality_profile_id", 0), ("radarr_root_folder", ""),
])
def test_an_admin_request_without_quality_profile_or_folder_is_422_and_stays_pending(
        api, field, value):
    api.monkeypatch.setattr(settings, field, value)
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 422
    rows = _rows(api.db, external_id="603")
    assert len(rows) == 1 and rows[0].status == STATUS_PENDING
    assert api.radarr.added == []


def test_an_admin_asking_for_a_title_already_open_is_409_and_adds_nothing(api):
    _make(api, api.member)
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 409 and api.radarr.added == []


def test_a_member_request_is_still_pending_and_adds_nothing(api):
    api.as_(api.member)
    r = api.c.post("/api/requests", json=_body())
    assert r.json()["status"] == STATUS_PENDING and api.radarr.added == []
