"""Authorization matrix for every room route, chat included (spec 10.1, Range A
acceptance 1 and 16, Range D): routes x identities, each cell an exact status. Real access tokens against
real session rows (no `current_user` override), so anonymous, disabled and revoked
identities are genuinely refused by the real dependency."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.main import app
from app.services import rooms

from tests.rooms_support import (
    auth_for, enable_rooms, hide_library, mk_library, mk_movie_file, mk_user, open_stream,
)

IDENTITIES = ["anonymous", "non_member", "invitee", "member", "controller", "host",
              "admin", "hidden_library", "disabled", "revoked"]


class World:
    pass


@pytest.fixture()
def w(db_session):
    db = db_session
    enable_rooms(db)
    w = World()
    w.db = db
    lib = mk_library(db)
    w.file = mk_movie_file(db, library=lib)
    users = {n: mk_user(db, n) for n in ("host", "member", "controller", "invitee", "non_member",
                                          "hidden_library", "disabled", "revoked")}
    users["admin"] = mk_user(db, "admin", role="admin")
    w.users = users
    hide_library(db, users["hidden_library"], lib)
    snap = rooms.create_room(db, users["host"], w.file.id)
    w.rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, users["host"], w.rid,
                 [users["member"].id, users["controller"].id, users["invitee"].id])
    rooms.join_room(db, users["member"], w.rid)
    rooms.join_room(db, users["controller"], w.rid)
    rooms.set_member_control(db, users["host"], w.rid, users["controller"].id, True)
    # the hidden-library user was invited before the library was hidden from them
    from app.models.room import RoomMember
    db.add(RoomMember(room_id=w.rid, user_id=users["hidden_library"].id, status="invited",
                      invited_by=users["host"].id))
    db.commit()
    w.headers = {}
    for name, u in users.items():
        if name == "disabled":
            hdr, _ = auth_for(db, u)
            u.is_active = False
            db.commit()
        elif name == "revoked":
            hdr, _ = auth_for(db, u, revoked=True)
        else:
            hdr, _ = auth_for(db, u)
        w.headers[name] = hdr
    w.headers["anonymous"] = {}
    from app.services import room_chat
    w.msg_id = room_chat.send_message(db, users["member"], w.rid, "matrix line")["id"]
    from app.services import room_limits
    room_limits.windows.reset()
    w.cid = {}
    for name in ("host", "member", "controller"):
        _s, cid = open_stream(users[name])
        w.cid[name] = cid

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    w.client = TestClient(app)
    yield w
    w.client.close()
    app.dependency_overrides.clear()


def _routes(w):
    rid, f = w.rid, w.file.id
    member = w.users["member"].id
    nobody = uuid.uuid4()
    cmd = lambda who="host": {"cmd_id": str(uuid.uuid4()), "type": "pause"}

    def sync(identity):
        cid = w.cid.get(identity, str(uuid.uuid4()))
        return {"client_id": cid, "state": "ready", "has_player": True, "pos_ms": 0, "rev": 0}

    A = "anonymous"
    # name: (method, path, body or callable(identity), {identity: status})
    ok_all_auth = {i: 200 for i in IDENTITIES}
    ok_all_auth.update({A: 401, "disabled": 401, "revoked": 401})
    return {
        "GET /people": ("GET", f"/api/rooms/people?media_file_id={f}", None, {
            **ok_all_auth, "hidden_library": 404}),
        "POST /": ("POST", "/api/rooms", {"media_file_id": str(f)}, {
            A: 401, "non_member": 201, "invitee": 201, "member": 409, "controller": 409,
            "host": 409, "admin": 201, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "GET /current": ("GET", "/api/rooms/current", None, ok_all_auth),
        "GET /invites": ("GET", "/api/rooms/invites", None, ok_all_auth),
        "GET /{id}": ("GET", f"/api/rooms/{rid}", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 200, "controller": 200,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/invites": ("POST", f"/api/rooms/{rid}/invites",
                               {"user_ids": [str(w.users["non_member"].id)]}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 403,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/join": ("POST", f"/api/rooms/{rid}/join", None, {
            A: 401, "non_member": 404, "invitee": 200, "member": 200, "controller": 200,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/decline": ("POST", f"/api/rooms/{rid}/decline", None, {
            A: 401, "non_member": 404, "invitee": 204, "member": 204, "controller": 204,
            "host": 204, "admin": 404, "hidden_library": 204, "disabled": 401, "revoked": 401}),
        "POST /{id}/leave": ("POST", f"/api/rooms/{rid}/leave", None, {
            A: 401, "non_member": 404, "invitee": 204, "member": 204, "controller": 204,
            "host": 204, "admin": 404, "hidden_library": 204, "disabled": 401, "revoked": 401}),
        "POST /{id}/end": ("POST", f"/api/rooms/{rid}/end", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 403,
            "host": 204, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "PATCH /{id}": ("PATCH", f"/api/rooms/{rid}", {"everyone_controls": True}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 403,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "PATCH /{id}/members/{uid}": ("PATCH", f"/api/rooms/{rid}/members/{member}",
                                      {"can_control": True}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 403,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/members/{uid}/remove": ("POST", f"/api/rooms/{rid}/members/{member}/remove", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 403,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/commands": ("POST", f"/api/rooms/{rid}/commands", cmd, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 200,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        # A video room has no queue: the controller-or-host answer is 409 (the music
        # room's own matrix is tests/api/test_room_queue_authz.py).
        "POST /{id}/queue": ("POST", f"/api/rooms/{rid}/queue", {"media_file_id": str(f)}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 409,
            "host": 409, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "PATCH /{id}/queue/{iid}": ("PATCH", f"/api/rooms/{rid}/queue/{nobody}", {"to_index": 1}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 409,
            "host": 409, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "DELETE /{id}/queue/{iid}": ("DELETE", f"/api/rooms/{rid}/queue/{nobody}", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": 409,
            "host": 409, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/sync": ("POST", f"/api/rooms/{rid}/sync", sync, {
            A: 401, "non_member": 404, "invitee": 404, "member": 200, "controller": 200,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "GET /{id}/messages": ("GET", f"/api/rooms/{rid}/messages", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 200, "controller": 200,
            "host": 200, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/messages": ("POST", f"/api/rooms/{rid}/messages", {"body": "hi"}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 201, "controller": 201,
            "host": 201, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "DELETE /{id}/messages/{mid}": ("DELETE", f"/api/rooms/{rid}/messages/{w.msg_id}", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 204, "controller": 403,
            "host": 403, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "POST /{id}/reactions": ("POST", f"/api/rooms/{rid}/reactions", {"emoji_id": "heart"}, {
            A: 401, "non_member": 404, "invitee": 404, "member": 204, "controller": 204,
            "host": 204, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "GET /admin/rooms/{id}/messages": ("GET", f"/api/admin/rooms/{rid}/messages", None, {
            A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
            "host": 403, "admin": 200, "hidden_library": 403, "disabled": 401, "revoked": 401}),
        "DELETE /admin/rooms/{id}/messages/{mid}": (
            "DELETE", f"/api/admin/rooms/{rid}/messages/{w.msg_id}", None, {
                A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
                "host": 403, "admin": 204, "hidden_library": 403, "disabled": 401, "revoked": 401}),
        "DELETE /admin/rooms/{id}": ("DELETE", f"/api/admin/rooms/{rid}", None, {
            A: 401, "non_member": 404, "invitee": 404, "member": 404, "controller": 404,
            "host": 404, "admin": 409, "hidden_library": 404, "disabled": 401, "revoked": 401}),
        "GET /admin/rooms": ("GET", "/api/admin/rooms", None, {
            A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
            "host": 403, "admin": 200, "hidden_library": 403, "disabled": 401, "revoked": 401}),
        "GET /admin/rooms/settings": ("GET", "/api/admin/rooms/settings", None, {
            A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
            "host": 403, "admin": 200, "hidden_library": 403, "disabled": 401, "revoked": 401}),
        "PUT /admin/rooms/settings": ("PUT", "/api/admin/rooms/settings", {"enabled": True}, {
            A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
            "host": 403, "admin": 200, "hidden_library": 403, "disabled": 401, "revoked": 401}),
        "POST /admin/rooms/{id}/end": ("POST", f"/api/admin/rooms/{rid}/end", None, {
            A: 401, "non_member": 403, "invitee": 403, "member": 403, "controller": 403,
            "host": 403, "admin": 204, "hidden_library": 403, "disabled": 401, "revoked": 401}),
    }


def _all_route_names():
    class _W:
        rid = uuid.uuid4()
        msg_id = uuid.uuid4()
        file = type("F", (), {"id": uuid.uuid4()})()
        users = {n: type("U", (), {"id": uuid.uuid4()})() for n in
                 ("member", "non_member")}
        cid = {}
    return list(_routes(_W).keys())


@pytest.mark.parametrize("identity", IDENTITIES)
@pytest.mark.parametrize("route", _all_route_names())
def test_status_matrix(w, route, identity):
    method, path, body, expected = _routes(w)[route]
    payload = body(identity) if callable(body) else body
    r = w.client.request(method, path, headers=w.headers[identity], json=payload)
    assert r.status_code == expected[identity], (route, identity, r.status_code, r.text)


def test_every_route_in_section_5_is_in_the_matrix():
    names = set(_all_route_names())
    # every registered room route, chat included, has a row (path params normalised). The
    # route table comes from the OpenAPI spec: this FastAPI wraps included routers.
    def norm(p):
        return (p.replace("/api/rooms", "").replace("/api/admin/rooms", "/admin/rooms")
                 .replace("{room_id}", "{id}").replace("{user_id}", "{uid}")
                 .replace("{message_id}", "{mid}").replace("{item_id}", "{iid}") or "/")
    registered = {f"{m.upper()} {norm(path)}" for path, item in app.openapi()["paths"].items()
                  if path.startswith(("/api/rooms", "/api/admin/rooms")) for m in item}
    assert registered == names, (registered - names, names - registered)


def test_unauthenticated_requests_never_reach_a_handler(w):
    for name, (method, path, body, _exp) in _routes(w).items():
        r = w.client.request(method, path, json=body(None) if callable(body) else body)
        assert r.status_code == 401, name


def test_hidden_library_title_is_byte_identical_to_an_unknown_id(w):
    """3.8: status, body and headers (except Date) of a hidden title and an unknown
    id must not differ, for create and for /people."""
    hdr = w.headers["hidden_library"]
    for method, path_for, body_for in (
        ("POST", lambda i: "/api/rooms", lambda i: {"media_file_id": str(i)}),
        ("GET", lambda i: f"/api/rooms/people?media_file_id={i}", lambda i: None),
    ):
        hid = w.client.request(method, path_for(w.file.id), headers=hdr, json=body_for(w.file.id))
        unk = w.client.request(method, path_for(uuid.uuid4()), headers=hdr, json=body_for(uuid.uuid4()))
        assert hid.status_code == unk.status_code == 404

        def shape(r):
            return (r.status_code, r.content, {k: v for k, v in r.headers.items() if k != "date"})
        assert shape(hid) == shape(unk)
    # join on a hidden title looks like a room that is not there
    j = w.client.post(f"/api/rooms/{w.rid}/join", headers=hdr)
    n = w.client.post(f"/api/rooms/{uuid.uuid4()}/join", headers=hdr)
    assert (j.status_code, j.content) == (n.status_code, n.content) == (404, b'{"detail":"room_not_found"}')


def test_invalid_command_bodies_are_422(w):
    h = w.headers["host"]
    url = f"/api/rooms/{w.rid}/commands"
    good = {"cmd_id": str(uuid.uuid4()), "type": "seek", "pos_ms": 1000}
    for bad in ({**good, "pos_ms": -1}, {**good, "pos_ms": 1.5}, {**good, "pos_ms": "10"},
                {**good, "type": "stop"}, {**good, "cmd_id": "nope"}, {**good, "extra": 1},
                {"type": "play"}):
        assert w.client.post(url, headers=h, json=bad).status_code == 422, bad
    assert w.client.post(url, headers=h, json=good).status_code == 200


def test_disabled_feature_is_404_on_routes_but_admin_settings_still_work(w):
    adm = w.headers["admin"]
    assert w.client.put("/api/admin/rooms/settings", headers=adm, json={"enabled": False}).status_code == 200
    r = w.client.get(f"/api/rooms/{w.rid}", headers=w.headers["host"])
    assert (r.status_code, r.json()) == (404, {"detail": "feature_disabled"})
    assert w.client.get("/api/admin/rooms/settings", headers=adm).json()["enabled"] is False
    assert w.client.get("/api/admin/rooms", headers=adm).status_code == 200


def test_admin_settings_bounds_and_defaults(w):
    adm = w.headers["admin"]
    for bad in ({"max_members": 1}, {"max_members": 13}, {"retention_days": 7},
                {"enabled": "yes"}, {"nope": 1}):
        assert w.client.put("/api/admin/rooms/settings", headers=adm, json=bad).status_code == 422, bad
    out = w.client.put("/api/admin/rooms/settings", headers=adm,
                       json={"max_members": 4}).json()
    assert out == {"enabled": True, "max_members": 4}


def test_clients_learn_whether_rooms_are_on(w):
    assert w.client.get("/api/client/features").json()["rooms"] == {"enabled": True}
    w.client.put("/api/admin/rooms/settings", headers=w.headers["admin"], json={"enabled": False})
    assert w.client.get("/api/client/features").json()["rooms"] == {"enabled": False}


def test_rooms_are_on_by_default(db_session):
    from app.services import room_settings
    room_settings.reset_cache()
    assert room_settings.get(db_session).enabled is True


def test_time_endpoint_is_never_cached(w):
    r = w.client.get("/api/time")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"


def test_admin_list_shows_clean_text_and_member_counts(w):
    w.users["host"].display_name = "<b>H</b>\u202e"
    w.db.commit()
    items = w.client.get("/api/admin/rooms", headers=w.headers["admin"]).json()
    assert len(items) == 1 and items[0]["members"] == 3 and items[0]["state"] == "open"
    assert items[0]["host"]["display_name"] == "<b>H</b>"
    assert w.client.post(f"/api/admin/rooms/{w.rid}/end", headers=w.headers["admin"]).status_code == 204
    after = w.client.get("/api/admin/rooms", headers=w.headers["admin"]).json()
    assert after[0]["state"] == "ended" and after[0]["ended_reason"] == "admin"
    assert w.client.post(f"/api/admin/rooms/{uuid.uuid4()}/end", headers=w.headers["admin"]).status_code == 404
