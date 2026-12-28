"""The Requests notification endpoints only know the three request kinds, so a row of
any other kind (a future feature's) never reaches the Requests screens, their unread
count, or their mark-all-read (Range A acceptance 12)."""
from __future__ import annotations

from sqlalchemy import select

from app.models.notification import Notification, REQUEST_KINDS


def _seed(db, user_id):
    rows = {
        "request_new": Notification(user_id=user_id, kind="request_new", title="a"),
        "request_available": Notification(user_id=user_id, kind="request_available", title="b"),
        "request_denied": Notification(user_id=user_id, kind="request_denied", title="c"),
        "room_invite": Notification(user_id=user_id, kind="room_invite", title="d"),
    }
    db.add_all(rows.values())
    db.commit()
    return rows


def test_an_unknown_kind_is_absent_from_the_list_and_the_unread_count(client, db_session):
    me = client.get("/api/auth/me").json()["id"]
    import uuid
    _seed(db_session, uuid.UUID(me))
    body = client.get("/api/requests/notifications").json()
    assert sorted(i["kind"] for i in body["items"]) == ["request_available", "request_denied", "request_new"]
    assert body["unread"] == 3


def test_mark_all_read_leaves_an_unknown_kind_unread(client, db_session):
    import uuid
    me = uuid.UUID(client.get("/api/auth/me").json()["id"])
    rows = _seed(db_session, me)
    body = client.post("/api/requests/notifications/read", json={}).json()
    assert body["unread"] == 0
    db_session.expire_all()
    assert db_session.get(Notification, rows["room_invite"].id).read_at is None
    assert all(db_session.get(Notification, rows[k].id).read_at is not None for k in REQUEST_KINDS)


def test_marking_an_unknown_kind_by_id_does_nothing(client, db_session):
    import uuid
    me = uuid.UUID(client.get("/api/auth/me").json()["id"])
    rows = _seed(db_session, me)
    client.post("/api/requests/notifications/read", json={"ids": [str(rows["room_invite"].id)]})
    db_session.expire_all()
    assert db_session.get(Notification, rows["room_invite"].id).read_at is None


def test_the_allowlist_is_exactly_the_three_request_kinds():
    assert set(REQUEST_KINDS) == {"request_new", "request_available", "request_denied"}
