"""Admin chat moderation (Q6, spec section 7, Sentinel S4 and S6) and the admin room
delete (amendments A6). Admins read and delete only through `/api/admin/rooms/...`;
every read and delete writes one audit line with ids and counts, never a body."""
from __future__ import annotations

import logging
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.deps import get_db
from app.main import app
from app.models.room import RoomMember, RoomMessage, WatchRoom
from app.services import room_chat, room_limits, rooms

from tests.rooms_support import auth_for, drain, enable_rooms, mk_movie_file, mk_user, open_stream, types


@pytest.fixture()
def w(db_session):
    db = db_session
    enable_rooms(db)
    w = type("W", (), {})()
    w.db = db
    w.mf = mk_movie_file(db, duration_sec=3600)
    w.host, w.b, w.out = (mk_user(db, n) for n in ("host", "bee", "outsider"))
    w.admin = mk_user(db, "admin", role="admin")
    w.rid = uuid.UUID(rooms.create_room(db, w.host, w.mf.id)["room"]["id"])
    rooms.invite(db, w.host, w.rid, [w.b.id])
    rooms.join_room(db, w.b, w.rid)
    w.msgs = []
    for i, who in enumerate((w.host, w.b, w.host)):
        room_limits.windows.reset()
        w.msgs.append(room_chat.send_message(db, who, w.rid, f"line {i} private"))
    w.s = {n: open_stream(u)[0] for n, u in (("host", w.host), ("b", w.b), ("out", w.out))}
    for s in w.s.values():
        drain(s)

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    w.client = TestClient(app)
    w.h = {n: auth_for(db, u)[0] for n, u in (("host", w.host), ("b", w.b), ("out", w.out),
                                               ("admin", w.admin))}
    yield w
    w.client.close()
    app.dependency_overrides.clear()


def _audit(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("room_admin")]


def test_admin_reads_any_room_chat_and_one_audit_line_is_written(w, caplog):
    caplog.set_level(logging.INFO, logger="f7five0")
    r = w.client.get(f"/api/admin/rooms/{w.rid}/messages", headers=w.h["admin"])
    assert r.status_code == 200
    assert [m["body"] for m in r.json()["items"]] == ["line 0 private", "line 1 private",
                                                      "line 2 private"]
    assert _audit(caplog) == [f"room_admin_read admin_id={w.admin.id} room_id={w.rid} count=3"]
    page = w.client.get(f"/api/admin/rooms/{w.rid}/messages?after_seq=1&limit=1",
                        headers=w.h["admin"]).json()
    assert [m["seq"] for m in page["items"]] == [2] and page["last_seq"] == 3


def test_admin_reads_an_ended_rooms_chat(w):
    rooms.end_room(w.db, w.host, w.rid)
    r = w.client.get(f"/api/admin/rooms/{w.rid}/messages", headers=w.h["admin"])
    assert r.status_code == 200 and len(r.json()["items"]) == 3
    assert w.client.get(f"/api/admin/rooms/{uuid.uuid4()}/messages",
                        headers=w.h["admin"]).status_code == 404


def test_admin_delete_is_a_tombstone_fanned_out_and_audited(w, caplog):
    caplog.set_level(logging.INFO, logger="f7five0")
    mid = w.msgs[1]["id"]
    r = w.client.delete(f"/api/admin/rooms/{w.rid}/messages/{mid}", headers=w.h["admin"])
    assert r.status_code == 204
    row = w.db.get(RoomMessage, uuid.UUID(mid))
    w.db.refresh(row)
    assert row.body == "" and row.deleted_by == w.admin.id and row.deleted_at is not None
    for n in ("host", "b"):
        ev = drain(w.s[n])
        assert types(ev) == ["room.message_deleted"]
        assert ev[0].data == {"room_id": str(w.rid), "id": mid, "seq": 2}
    assert drain(w.s["out"]) == []
    assert _audit(caplog) == [
        f"room_admin_delete admin_id={w.admin.id} room_id={w.rid} message_id={mid} count=1"]
    # a message id from another room through this room is 404
    h2 = mk_user(w.db, "h2")
    r2 = uuid.UUID(rooms.create_room(w.db, h2, w.mf.id)["room"]["id"])
    other = room_chat.send_message(w.db, h2, r2, "elsewhere")
    assert w.client.delete(f"/api/admin/rooms/{w.rid}/messages/{other['id']}",
                           headers=w.h["admin"]).status_code == 404
    assert w.db.get(RoomMessage, uuid.UUID(other["id"])).body == "elsewhere"


def test_admin_delete_on_an_ended_room_sends_nothing(w):
    rooms.end_room(w.db, w.host, w.rid)
    for s in w.s.values():
        drain(s)
    assert w.client.delete(f"/api/admin/rooms/{w.rid}/messages/{w.msgs[0]['id']}",
                           headers=w.h["admin"]).status_code == 204
    assert all(drain(s) == [] for s in w.s.values())


@pytest.mark.parametrize("who", ["host", "b", "out"])
def test_admin_chat_routes_refuse_non_admins(w, who):
    mid = w.msgs[0]["id"]
    rooms.end_room(w.db, w.host, w.rid)
    for method, path, expected in (("GET", f"/api/admin/rooms/{w.rid}/messages", 403),
                                   ("DELETE", f"/api/admin/rooms/{w.rid}/messages/{mid}", 403),
                                   # A6: the room delete is 404 for a non-admin
                                   ("DELETE", f"/api/admin/rooms/{w.rid}", 404)):
        r = w.client.request(method, path, headers=w.h[who])
        assert r.status_code == expected, (method, path, r.status_code)
        assert w.client.request(method, path).status_code == 401
    assert w.db.get(RoomMessage, uuid.UUID(mid)).body == "line 0 private"
    assert w.db.get(WatchRoom, w.rid) is not None


def test_member_delete_route_is_404_for_an_admin(w):
    r = w.client.delete(f"/api/rooms/{w.rid}/messages/{w.msgs[0]['id']}", headers=w.h["admin"])
    assert r.status_code == 404
    assert w.client.get(f"/api/rooms/{w.rid}/messages", headers=w.h["admin"]).status_code == 404
    assert w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h["admin"],
                         json={"body": "admin speaking"}).status_code == 404


# ---- admin room delete (A6) ---------------------------------------------------------
def test_room_delete_refuses_an_open_room(w):
    r = w.client.delete(f"/api/admin/rooms/{w.rid}", headers=w.h["admin"])
    assert (r.status_code, r.json()) == (409, {"detail": "room_open"})
    assert w.db.get(WatchRoom, w.rid) is not None


def test_room_delete_removes_the_room_members_and_messages_and_logs_counts(w, caplog):
    caplog.set_level(logging.INFO, logger="f7five0")
    other_host = mk_user(w.db, "keeper")
    keep = uuid.UUID(rooms.create_room(w.db, other_host, w.mf.id)["room"]["id"])
    kept = room_chat.send_message(w.db, other_host, keep, "stays")
    rooms.end_room(w.db, w.host, w.rid)
    r = w.client.delete(f"/api/admin/rooms/{w.rid}", headers=w.h["admin"])
    assert r.status_code == 204
    w.db.expire_all()
    assert w.db.get(WatchRoom, w.rid) is None
    for model in (RoomMember, RoomMessage):
        assert w.db.scalar(select(func.count()).select_from(model)
                           .where(model.room_id == w.rid)) == 0
    assert w.db.get(RoomMessage, uuid.UUID(kept["id"])).body == "stays"
    assert _audit(caplog) == [
        f"room_admin_room_delete admin_id={w.admin.id} room_id={w.rid} message_count=3"]
    assert w.client.delete(f"/api/admin/rooms/{w.rid}", headers=w.h["admin"]).status_code == 404
    listed = [x["id"] for x in w.client.get("/api/admin/rooms", headers=w.h["admin"]).json()]
    assert str(w.rid) not in listed and str(keep) in listed


def test_fk_cascade_alone_clears_the_children(w):
    """The foreign keys carry the cascade too: a raw delete of the room row (no
    explicit child deletes) leaves no member or message row."""
    from sqlalchemy import delete

    rooms.end_room(w.db, w.host, w.rid)
    w.db.execute(delete(WatchRoom).where(WatchRoom.id == w.rid))
    w.db.commit()
    for model in (RoomMember, RoomMessage):
        assert w.db.scalar(select(func.count()).select_from(model)
                           .where(model.room_id == w.rid)) == 0


def test_admin_list_counts_live_messages(w):
    w.client.delete(f"/api/admin/rooms/{w.rid}/messages/{w.msgs[0]['id']}", headers=w.h["admin"])
    items = w.client.get("/api/admin/rooms", headers=w.h["admin"]).json()
    assert items[0]["messages"] == 2


def test_admin_list_pages_by_limit_and_before(w):
    """A6: ended rooms accumulate, so the list pages (limit default 100, max 500)."""
    from datetime import datetime, timedelta, timezone
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    w.db.query(WatchRoom).filter(WatchRoom.id == w.rid).update({"created_at": base})
    for i in range(1, 5):
        room_limits.windows.reset()
        u = mk_user(w.db, f"pager{i}")
        rid = uuid.UUID(rooms.create_room(w.db, u, w.mf.id)["room"]["id"])
        rooms.end_room(w.db, u, rid)
        # two rooms share one created_at, so the id breaks the tie
        w.db.query(WatchRoom).filter(WatchRoom.id == rid).update(
            {"created_at": base + timedelta(minutes=min(i, 3))})
    w.db.commit()
    everything = [r["id"] for r in w.client.get("/api/admin/rooms", headers=w.h["admin"]).json()]
    assert len(everything) == 5
    got, before = [], None
    while True:
        q = "/api/admin/rooms?limit=2" + (f"&before={before}" if before else "")
        page = w.client.get(q, headers=w.h["admin"]).json()
        if not page:
            break
        assert len(page) <= 2
        got += [r["id"] for r in page]
        before = page[-1]["id"]
    assert got == everything and len(set(got)) == 5
    assert got[-1] == str(w.rid)
    for bad in ("limit=0", "limit=501", "before=nope"):
        assert w.client.get(f"/api/admin/rooms?{bad}", headers=w.h["admin"]).status_code == 422
    assert w.client.get(f"/api/admin/rooms?before={uuid.uuid4()}", headers=w.h["admin"]).json() == []
    assert len(rooms.admin_list(w.db, limit=10_000)) == 5           # the service clamps too
    assert rooms.ADMIN_LIST_DEFAULT == 100 and rooms.ADMIN_LIST_MAX == 500
