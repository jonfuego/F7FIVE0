"""Cross-room IDOR on the member routes (spec 10.2, Checker Range A S1).

The host of room A names a user who is a member of room B on the three routes that take
a member as a target: `PATCH /{id}/members/{uid}`, `POST /{id}/members/{uid}/remove` and
`PATCH /{id} {host_user_id}`. Each must answer 404 `member_not_found` (the target is not
in THIS room) and leave room B, and room A, exactly as they were. A target lookup that
finds the member in any room (Checker's mutant M5) fails every case here.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.deps import get_db
from app.main import app
from app.models.room import RoomMember, WatchRoom
from app.services import rooms

from tests.rooms_support import auth_for, enable_rooms, mk_library, mk_movie_file, mk_user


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
    w.host_a, w.host_b, w.in_b, w.invited_b, w.in_a = (
        mk_user(db, n) for n in ("hosta", "hostb", "inb", "invitedb", "ina"))
    a = rooms.create_room(db, w.host_a, w.file.id)
    b = rooms.create_room(db, w.host_b, w.file.id)
    w.a, w.b = uuid.UUID(a["room"]["id"]), uuid.UUID(b["room"]["id"])
    rooms.invite(db, w.host_a, w.a, [w.in_a.id])
    rooms.join_room(db, w.in_a, w.a)
    rooms.invite(db, w.host_b, w.b, [w.in_b.id, w.invited_b.id])
    rooms.join_room(db, w.in_b, w.b)                 # invited_b stays `invited`
    w.hdr = auth_for(db, w.host_a)[0]

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    w.client = TestClient(app)
    yield w
    w.client.close()
    app.dependency_overrides.clear()


def _state(w) -> tuple:
    """Everything the three routes could touch, for both rooms, read fresh."""
    w.db.expire_all()
    rows = w.db.scalars(select(RoomMember).order_by(RoomMember.room_id, RoomMember.user_id)).all()
    members = sorted((str(m.room_id), str(m.user_id), m.status, bool(m.can_control),
                      m.left_at is None) for m in rows)
    hosts = sorted((str(r.id), str(r.host_user_id), bool(r.everyone_controls), r.state, r.rev)
                   for r in w.db.scalars(select(WatchRoom)))
    return members, hosts


CASES = {
    "set_control": lambda w, uid: w.client.patch(
        f"/api/rooms/{w.a}/members/{uid}", headers=w.hdr, json={"can_control": True}),
    "remove": lambda w, uid: w.client.post(
        f"/api/rooms/{w.a}/members/{uid}/remove", headers=w.hdr),
    "host_transfer": lambda w, uid: w.client.patch(
        f"/api/rooms/{w.a}", headers=w.hdr, json={"host_user_id": str(uid)}),
}


@pytest.mark.parametrize("target", ["joined_in_b", "invited_in_b", "host_of_b"])
@pytest.mark.parametrize("route", list(CASES))
def test_host_of_a_cannot_act_on_a_member_of_room_b(w, route, target):
    uid = {"joined_in_b": w.in_b, "invited_in_b": w.invited_b, "host_of_b": w.host_b}[target].id
    before = _state(w)
    r = CASES[route](w, uid)
    assert r.status_code == 404, (route, target, r.status_code, r.text)
    assert r.json() == {"detail": "member_not_found"}
    assert _state(w) == before                       # room B and room A unchanged
    # the same call against a real member of A works, so the 404 is about the room
    ok = CASES[route](w, w.in_a.id)
    assert ok.status_code in (200, 204), (route, ok.status_code, ok.text)
