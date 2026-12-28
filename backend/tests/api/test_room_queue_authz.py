"""The music room's queue routes x identities (spec 10.1 style), over HTTP with real access
tokens, plus the request-body rules. The video room's rows are in test_rooms_authz.py."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.main import app
from app.models.room import RoomMember
from app.services import room_limits, room_queue, rooms

from tests.rooms_support import (
    auth_for, enable_rooms, hide_library, mk_library, mk_track_file, mk_user,
)

IDENTITIES = ["anonymous", "non_member", "invitee", "member", "controller", "host",
              "admin", "hidden_library", "disabled", "revoked"]
A = "anonymous"


class World:
    pass


@pytest.fixture()
def w(db_session):
    db = db_session
    enable_rooms(db)
    w = World()
    w.db = db
    lib = mk_library(db)
    w.tracks = [mk_track_file(db, title=f"T{i}", library=lib) for i in range(4)]
    users = {n: mk_user(db, n) for n in ("host", "member", "controller", "invitee", "non_member",
                                          "hidden_library", "disabled", "revoked")}
    users["admin"] = mk_user(db, "admin", role="admin")
    w.users = users
    hide_library(db, users["hidden_library"], lib)
    snap = rooms.create_room(db, users["host"], w.tracks[0].id)
    w.rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, users["host"], w.rid, [users["member"].id, users["controller"].id, users["invitee"].id])
    rooms.join_room(db, users["member"], w.rid)
    rooms.join_room(db, users["controller"], w.rid)
    rooms.set_member_control(db, users["host"], w.rid, users["controller"].id, True)
    db.add(RoomMember(room_id=w.rid, user_id=users["hidden_library"].id, status="invited",
                      invited_by=users["host"].id))
    db.commit()
    w.headers = {}
    for name, u in users.items():
        if name == "disabled":
            hdr, _ = auth_for(db, u)
            u.is_active = False
            db.commit()
        else:
            hdr, _ = auth_for(db, u, revoked=(name == "revoked"))
        w.headers[name] = hdr
    w.headers[A] = {}
    w.queue = room_queue.add(db, users["host"], w.rid, [w.tracks[1].id, w.tracks[2].id])["queue"]
    room_limits.windows.reset()

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    w.client = TestClient(app)
    yield w
    w.client.close()
    app.dependency_overrides.clear()


def _expect(ok):
    return {A: 401, "non_member": 404, "invitee": 404, "member": 403, "controller": ok,
            "host": ok, "admin": 404, "hidden_library": 404, "disabled": 401, "revoked": 401}


def _routes(w):
    base = f"/api/rooms/{w.rid}/queue"
    item = w.queue[2]["id"]
    return {
        "POST /{id}/queue": ("POST", base, {"media_file_id": str(w.tracks[3].id)}, _expect(201)),
        "PATCH /{id}/queue/{iid}": ("PATCH", f"{base}/{item}", {"to_index": 1}, _expect(200)),
        "DELETE /{id}/queue/{iid}": ("DELETE", f"{base}/{item}", None, _expect(200)),
    }


@pytest.mark.parametrize("identity", IDENTITIES)
@pytest.mark.parametrize("route", ["POST /{id}/queue", "PATCH /{id}/queue/{iid}", "DELETE /{id}/queue/{iid}"])
def test_queue_status_matrix(w, route, identity):
    method, path, body, expected = _routes(w)[route]
    r = w.client.request(method, path, headers=w.headers[identity], json=body)
    assert r.status_code == expected[identity], (route, identity, r.status_code, r.text)


def test_a_successful_queue_reply_carries_the_queue_and_the_next_item(w):
    r = w.client.post(f"/api/rooms/{w.rid}/queue", headers=w.headers["controller"],
                      json={"media_file_ids": [str(w.tracks[3].id)]})
    assert r.status_code == 201
    j = r.json()
    assert [i["current"] for i in j["queue"]] == [True, False, False, False]
    assert j["queue_rev"] == 3 and j["next_media_file_id"] == str(w.tracks[1].id)


def test_queue_bodies_are_validated(w):
    h, url = w.headers["host"], f"/api/rooms/{w.rid}/queue"
    t = str(w.tracks[3].id)
    for bad in ({}, {"media_file_id": t, "media_file_ids": [t]}, {"media_file_ids": []},
                {"media_file_ids": [t] * (room_limits.MAX_QUEUE_ADD + 1)}, {"media_file_id": "nope"},
                {"media_file_id": t, "extra": 1}):
        assert w.client.post(url, headers=h, json=bad).status_code == 422, bad
    item = w.queue[1]["id"]
    for bad in ({}, {"to_index": -1}, {"to_index": 1.5}, {"to_index": "1"}, {"to_index": 1, "x": 1},
                {"to_index": room_limits.MAX_QUEUE_ITEMS + 1}):
        assert w.client.patch(f"{url}/{item}", headers=h, json=bad).status_code == 422, bad
    assert w.client.patch(f"{url}/not-a-uuid", headers=h, json={"to_index": 1}).status_code == 422
    assert len(w.client.get(f"/api/rooms/{w.rid}", headers=h).json()["queue"]) == 3


def test_a_hidden_track_and_an_unknown_id_look_the_same_on_add(w):
    lib2 = mk_library(w.db)
    secret = mk_track_file(w.db, title="Secret", library=lib2)
    hide_library(w.db, w.users["host"], lib2)
    h, url = w.headers["host"], f"/api/rooms/{w.rid}/queue"
    hid = w.client.post(url, headers=h, json={"media_file_id": str(secret.id)})
    unk = w.client.post(url, headers=h, json={"media_file_id": str(uuid.uuid4())})

    def shape(r):
        return (r.status_code, r.content, {k: v for k, v in r.headers.items() if k != "date"})
    assert shape(hid) == shape(unk) and hid.status_code == 404


def test_the_rooms_body_cap_covers_the_queue_routes(w):
    big = {"media_file_ids": [str(uuid.uuid4()) for _ in range(50)], "pad": "x" * 3000}
    r = w.client.post(f"/api/rooms/{w.rid}/queue", headers=w.headers["host"], json=big)
    assert r.status_code == 413 and r.json() == {"detail": "body_too_large"}


def test_fifty_ids_fit_the_four_kilobyte_cap(w):
    import json

    ids = [str(uuid.uuid4()) for _ in range(room_limits.MAX_QUEUE_ADD)]
    assert len(json.dumps({"media_file_ids": ids}).encode()) < room_limits.MAX_BODY_BYTES


def test_a_disabled_feature_hides_the_queue_routes(w):
    w.client.put("/api/admin/rooms/settings", headers=w.headers["admin"], json={"enabled": False})
    r = w.client.post(f"/api/rooms/{w.rid}/queue", headers=w.headers["host"],
                      json={"media_file_id": str(w.tracks[3].id)})
    assert (r.status_code, r.json()) == (404, {"detail": "feature_disabled"})
