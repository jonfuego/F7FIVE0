"""Media requests API: create / dedupe / approve / deny / list / permissions, and
the sync flip to available. The *arr clients are replaced by fakes (no network)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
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
        self.fail_search: str | None = None
        self.lookup: list[dict] = []
        self.library: dict[int, dict] = {}   # what the *arr already holds, by external id
        self.searches: list[int] = []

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

    def _find(self, ext):
        if self.fail:
            raise ArrClientError(self.fail)
        return self.library.get(ext)

    find_movie = _find
    find_series = _find

    def _search(self, arr_id):
        if self.fail_search:
            raise ArrClientError(self.fail_search)
        self.searches.append(arr_id)
        return {"id": 99}

    search_movie = _search
    search_series = _search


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
    assert api.radarr.added == [(603, 4, r"D:\Movies")]
    assert _status(api.db, r.json()["id"]) == STATUS_APPROVED


def test_an_admins_own_series_request_is_added_to_sonarr(api):
    r = api.c.post("/api/requests", json=_body(KIND_SERIES, "81189", "Breaking Bad"))
    assert r.status_code == 201 and r.json()["status"] == STATUS_APPROVED
    assert api.sonarr.added == [(81189, 7, r"D:\TV")]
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
    assert ok.status_code == 200 and api.radarr.added == [(603, 4, r"D:\Movies")]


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


# ---------------------------------------------------------------- stuck flag + retry search
def _approved(api, user, days_ago, kind=KIND_MOVIE, ext="603", status=STATUS_APPROVED):
    r = _make(api, user, kind, ext, status=status)
    r.approved_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    api.db.commit()
    return r


def test_approving_stamps_approved_at_and_a_fresh_approval_is_not_stuck(api):
    req = _make(api, api.member)
    body = api.c.post(f"/api/requests/{req.id}/approve").json()
    assert body["approved_at"] is not None and body["stuck"] is False
    own = api.c.post("/api/requests", json=_body(KIND_SERIES, "81189", "BB")).json()
    assert own["approved_at"] is not None and own["stuck"] is False


def test_approved_for_more_than_three_days_is_stuck_in_both_lists(api):
    old = _approved(api, api.member, 3.5, ext="1")
    fresh = _approved(api, api.member, 2.5, ext="2")
    admin_view = {x["external_id"]: x for x in api.c.get("/api/requests").json()}
    assert admin_view["1"]["stuck"] is True and admin_view["2"]["stuck"] is False
    api.as_(api.member)
    mine = {x["external_id"]: x for x in api.c.get("/api/requests/mine").json()}
    assert mine["1"]["stuck"] is True and mine["2"]["stuck"] is False
    assert str(old.id) and str(fresh.id)


@pytest.mark.parametrize("status", [STATUS_PENDING, STATUS_AVAILABLE, STATUS_DENIED])
def test_only_an_approved_request_can_be_stuck(api, status):
    _approved(api, api.member, 10, status=status)
    assert api.c.get("/api/requests").json()[0]["stuck"] is False


def test_an_approved_row_with_no_approval_time_is_not_stuck(api):
    _make(api, api.member, status=STATUS_APPROVED)
    assert api.c.get("/api/requests").json()[0]["stuck"] is False


def test_retry_search_movie_asks_radarr_to_search_the_movie_it_holds(api):
    api.radarr.library = {603: {"id": 41}}
    req = _approved(api, api.member, 4)
    r = api.c.post(f"/api/requests/{req.id}/retry-search")
    assert r.status_code == 200 and r.json()["status"] == STATUS_APPROVED
    assert api.radarr.searches == [41] and api.sonarr.searches == []


def test_retry_search_series_asks_sonarr(api):
    api.sonarr.library = {81189: {"id": 7}}
    req = _approved(api, api.member, 4, KIND_SERIES, "81189")
    assert api.c.post(f"/api/requests/{req.id}/retry-search").status_code == 200
    assert api.sonarr.searches == [7] and api.radarr.searches == []


def test_retry_search_is_409_when_the_arr_no_longer_holds_the_title(api):
    req = _approved(api, api.member, 4)
    r = api.c.post(f"/api/requests/{req.id}/retry-search")
    assert r.status_code == 409 and r.json()["detail"] == "not_in_arr"
    assert api.radarr.searches == []


@pytest.mark.parametrize("status", [STATUS_PENDING, STATUS_AVAILABLE, STATUS_DENIED])
def test_retry_search_only_for_an_approved_request(api, status):
    api.radarr.library = {603: {"id": 41}}
    req = _approved(api, api.member, 4, status=status)
    r = api.c.post(f"/api/requests/{req.id}/retry-search")
    assert r.status_code == 409 and api.radarr.searches == []


def test_retry_search_arr_failures_are_502(api):
    api.radarr.library = {603: {"id": 41}}
    req = _approved(api, api.member, 4)
    api.radarr.fail_search = "boom"
    r = api.c.post(f"/api/requests/{req.id}/retry-search")
    assert r.status_code == 502 and r.json()["detail"].startswith("arr_search_failed")
    api.radarr.fail_search = None
    api.radarr.fail = "down"
    assert api.c.post(f"/api/requests/{req.id}/retry-search").status_code == 502
    assert api.c.post(f"/api/requests/{uuid.uuid4()}/retry-search").status_code == 404


def test_a_member_cannot_retry_a_search(api):
    api.radarr.library = {603: {"id": 41}}
    req = _approved(api, api.member, 4)
    api.as_(api.member)
    assert api.c.post(f"/api/requests/{req.id}/retry-search").status_code == 403
    assert api.radarr.searches == []


# ---------------------------------------------------------------- notifications (in-app)
def _notes(db, user):
    from app.models.notification import Notification

    db.expire_all()
    return db.scalars(
        select(Notification).where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
    ).all()


def test_a_member_request_notifies_every_active_admin_but_not_the_requester(api):
    admin2 = _user(api.db, "ada", "admin")
    gone = _user(api.db, "old", "admin")
    gone.is_active = False
    api.db.commit()
    api.as_(api.member)
    rid = api.c.post("/api/requests", json=_body()).json()["id"]
    for admin in (api.admin, admin2):
        (n,) = _notes(api.db, admin)
        assert n.kind == "request_new" and str(n.request_id) == rid
        assert "Mia" in n.title and "The Matrix" in n.title and n.read_at is None
    assert _notes(api.db, gone) == []
    assert _notes(api.db, api.member) == [] and _notes(api.db, api.other) == []


def test_an_admins_own_request_and_a_duplicate_notify_nobody(api):
    api.c.post("/api/requests", json=_body())               # admin's own, approved
    assert _notes(api.db, api.admin) == []
    api.as_(api.member)
    api.c.post("/api/requests", json=_body(ext="9", title="Other"))   # one for the admin
    api.c.post("/api/requests", json=_body(ext="9", title="Other"))   # 409
    assert len(_notes(api.db, api.admin)) == 1


def test_losing_the_insert_race_leaves_no_notification(api):
    _make(api, api.other)
    api.as_(api.member)
    api.monkeypatch.setattr(api.db, "scalar", lambda *_a, **_k: None)
    assert api.c.post("/api/requests", json=_body()).status_code == 409
    assert _notes(api.db, api.admin) == []


def test_denying_notifies_the_requester_with_the_note(api):
    req = _make(api, api.member)
    api.c.post(f"/api/requests/{req.id}/deny", json={"note": "already own it"})
    (n,) = _notes(api.db, api.member)
    assert n.kind == "request_denied" and n.request_id == req.id
    assert "The Matrix" in n.title and n.body == "already own it"


def test_an_admin_denying_their_own_pending_request_is_notified(api):
    # An admin can have a pending self-request if the arr refused the add.
    req = _make(api, api.admin)
    api.c.post(f"/api/requests/{req.id}/deny", json={})
    (note,) = _notes(api.db, api.admin)
    assert note.kind == "request_denied" and note.request_id == req.id


@pytest.mark.parametrize("status", [STATUS_APPROVED, STATUS_AVAILABLE, STATUS_DENIED])
def test_only_a_pending_request_can_be_denied(api, status):
    req = _make(api, api.member, status=status)
    r = api.c.post(f"/api/requests/{req.id}/deny", json={})
    assert r.status_code == 409
    assert _status(api.db, str(req.id)) == status
    assert _notes(api.db, api.member) == []


def test_the_sync_flip_notifies_the_requester_once(api):
    req = _make(api, api.member, ext="603", status=STATUS_APPROVED)
    _make(api, api.other, ext="11", status=STATUS_PENDING)
    sync._resolve_requests(api.db, KIND_MOVIE, 603)
    api.db.commit()
    sync._resolve_requests(api.db, KIND_MOVIE, 603)   # the next sync pass
    api.db.commit()
    (n,) = _notes(api.db, api.member)
    assert n.kind == "request_available" and n.request_id == req.id
    assert "The Matrix" in n.title
    assert _notes(api.db, api.other) == []


def test_the_list_is_mine_only_newest_first_with_an_unread_count(api):
    _make(api, api.member)
    api.c.post(f"/api/requests/{_make(api, api.member, ext='2', title='B').id}/deny", json={})
    api.as_(api.member)
    got = api.c.get("/api/requests/notifications").json()
    assert got["unread"] == 1 and len(got["items"]) == 1
    assert got["items"][0]["kind"] == "request_denied" and got["items"][0]["read"] is False
    api.as_(api.other)
    assert api.c.get("/api/requests/notifications").json() == {"unread": 0, "items": []}


def test_marking_read_by_id_or_all_and_never_someone_elses(api):
    api.as_(api.member)
    for ext in ("1", "2", "3"):
        api.c.post("/api/requests", json=_body(ext=ext, title=f"T{ext}"))
    api.as_(api.admin)
    items = api.c.get("/api/requests/notifications").json()["items"]
    assert len(items) == 3
    api.as_(api.other)
    r = api.c.post("/api/requests/notifications/read", json={"ids": [items[0]["id"]]})
    assert r.status_code == 200 and r.json()["unread"] == 0
    api.as_(api.admin)
    assert api.c.get("/api/requests/notifications").json()["unread"] == 3   # untouched
    r = api.c.post("/api/requests/notifications/read", json={"ids": [items[0]["id"]]})
    assert r.json()["unread"] == 2
    r = api.c.post("/api/requests/notifications/read", json={})
    assert r.json()["unread"] == 0
    assert all(i["read"] for i in api.c.get("/api/requests/notifications").json()["items"])


def test_arr_errors_never_echo_a_secret_back_to_the_requester(api):
    """ArrClientError can include the upstream response body or the URL with an
    api key; it is not safe to hand that string to an ordinary requester."""
    api.radarr.fail = "https://arr.test/api/v3/movie?apikey=secret-key: failed"
    r = api.c.post("/api/requests", json=_body())
    assert r.status_code == 502
    assert "secret-key" not in r.text and "arr.test" not in r.text
    req = _rows(api.db, external_id="603")[0]
    api.radarr.fail = "GET /api/v3/movie?apikey=secret-key failed"
    r = api.c.post(f"/api/requests/{req.id}/approve")
    assert r.status_code == 502 and "secret-key" not in r.text
