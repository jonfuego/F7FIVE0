"""Watch Together chat and reactions (spec section 7, 10.2, 10.3; amendments A6).

Service-level tests plus the HTTP routes. The 50-sender seq proof is in
`test_room_chat_pg.py`; admin moderation in `test_room_chat_admin.py`; log
redaction in `test_room_log_redaction.py`.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.deps import get_db
from app.main import app
from app.models.room import RoomMessage, WatchRoom
from app.services import room_chat, room_limits, rooms

from tests.rooms_support import (
    auth_for, drain, enable_rooms, mk_movie_file, mk_user, open_stream, types,
)

# Section 10.3 payload list.
PAYLOADS = {
    "img": "<img src=x onerror=alert(1)>",
    "script": "<script>alert(1)</script>",
    "js_link": "javascript:alert(1)",
    "svg": "\"'><svg onload=1>",
    "bidi": "abc\u202edcba\u2066x\u2069",
    "zero_width": "a\u200b\u200b\u200c\u200d\u2060\ufeffb",
    "long_token": "x" * 10_000,
    "zwj_emoji": "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466",
    "null_byte": "a\x00b",
}

# What the cleaner must produce from each (None: refused as too long).
CLEANED = {
    "img": "<img src=x onerror=alert(1)>",
    "script": "<script>alert(1)</script>",
    "js_link": "javascript:alert(1)",
    "svg": "\"'><svg onload=1>",
    "bidi": "abcdcbax",
    "zero_width": "ab",
    "long_token": None,
    "zwj_emoji": "\U0001F468\U0001F469\U0001F467\U0001F466",
    "null_byte": "ab",
}


class World:
    pass


@pytest.fixture()
def w(db_session):
    db = db_session
    enable_rooms(db)
    w = World()
    w.db = db
    w.mf = mk_movie_file(db, title="Chat Movie", duration_sec=3600)
    w.host, w.b, w.c, w.out = (mk_user(db, n) for n in ("host", "bee", "cee", "outsider"))
    w.rid = uuid.UUID(rooms.create_room(db, w.host, w.mf.id)["room"]["id"])
    rooms.invite(db, w.host, w.rid, [w.b.id, w.c.id])
    rooms.join_room(db, w.host, w.rid)
    rooms.join_room(db, w.b, w.rid)
    w.s = {n: open_stream(u)[0] for n, u in (("host", w.host), ("b", w.b), ("c", w.c),
                                              ("out", w.out))}
    for s in w.s.values():
        drain(s)
    return w


@pytest.fixture()
def http(w):
    def override():
        yield w.db
    app.dependency_overrides[get_db] = override
    w.client = TestClient(app)
    w.h = {n: auth_for(w.db, u)[0] for n, u in (("host", w.host), ("b", w.b), ("c", w.c),
                                                 ("out", w.out))}
    w.admin = mk_user(w.db, "admin", role="admin")
    w.h["admin"] = auth_for(w.db, w.admin)[0]
    yield w
    w.client.close()
    app.dependency_overrides.clear()


# ---- the cleaner (section 7) ---------------------------------------------------------
@pytest.mark.parametrize("name", sorted(PAYLOADS))
def test_clean_body_payloads(name):
    if CLEANED[name] is None:
        with pytest.raises(room_chat.BodyError) as e:
            room_chat.clean_body(PAYLOADS[name])
        assert e.value.code == "message_too_long"
    else:
        assert room_chat.clean_body(PAYLOADS[name]) == CLEANED[name]


def test_shared_vectors_match_the_server_cleaner():
    """frontend/lib/room-chat.cases.json is read by the web and mobile mirrors too."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "frontend" / "lib" / "room-chat.cases.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    assert len(cases) >= 25
    for case in cases:
        if "error" in case:
            with pytest.raises(room_chat.BodyError) as e:
                room_chat.clean_body(case["in"])
            assert e.value.code == case["error"], case
        else:
            assert room_chat.clean_body(case["in"]) == case["out"], case


def test_clean_body_newlines_controls_and_nfc():
    assert room_chat.clean_body("  a\r\n\r\n\n  b\n\n\nc  ") == "a\nb\nc"
    assert room_chat.clean_body("a\tb\x07c\x1bd") == "abcd"
    assert room_chat.clean_body("e\u0301") == "\u00e9"                    # NFC
    assert room_chat.clean_body("a\u2028b\u2029c") == "a\nb\nc"
    for empty in ("", "   ", "\n\n", "\u200b\u202e", "\x00\x01", None, 5):
        with pytest.raises(room_chat.BodyError) as e:
            room_chat.clean_body(empty)
        assert e.value.code == "message_empty"


def test_limits_are_500_code_points_and_2000_bytes():
    assert len(room_chat.clean_body("a" * 500)) == 500
    with pytest.raises(room_chat.BodyError):
        room_chat.clean_body("a" * 501)
    four_byte = "\U0001F600"                                           # 4 UTF-8 bytes each
    assert room_chat.clean_body(four_byte * 500) == four_byte * 500    # 500 cp, 2000 bytes
    three = "\u20ac"                                                    # 3 bytes
    assert len(room_chat.clean_body(three * 500).encode()) == 1500
    # 2000 bytes is reachable only at 500 cp of 4 bytes; one byte more is refused
    with pytest.raises(room_chat.BodyError):
        room_chat.clean_body(four_byte * 500 + "a")
    # the zero-width padding does not count (it is removed before measuring)
    assert room_chat.clean_body("a" * 500 + "\u200b" * 900) == "a" * 500


def test_payloads_are_stored_cleaned_and_fan_out_cleaned(w):
    for name, raw in PAYLOADS.items():
        if CLEANED[name] is None:
            with pytest.raises(rooms.RoomError) as e:
                room_chat.send_message(w.db, w.host, w.rid, raw)
            assert (e.value.status, e.value.code) == (422, "message_too_long")
            continue
        room_limits.windows.reset()
        out = room_chat.send_message(w.db, w.host, w.rid, raw)
        assert out["body"] == CLEANED[name]
        row = w.db.get(RoomMessage, uuid.UUID(out["id"]))
        assert row.body == CLEANED[name]
        ev = [e for e in drain(w.s["b"]) if e.type == "room.message"]
        assert ev[-1].data["body"] == CLEANED[name]


def test_sender_name_comes_from_the_server_and_is_cleaned(w):
    w.host.display_name = "<b>Ho\u202est</b>\u200b\n"
    w.db.commit()
    out = room_chat.send_message(w.db, w.host, w.rid, "hi")
    assert out["display_name"] == "<b>Host</b>"
    listed = room_chat.list_messages(w.db, w.b, w.rid)["items"]
    assert listed[-1]["display_name"] == "<b>Host</b>"


# ---- seq, fan-out, reads --------------------------------------------------------------
def test_seq_is_contiguous_and_the_event_reaches_members_only(w):
    seqs = []
    for i in range(4):
        room_limits.windows.reset()
        seqs.append(room_chat.send_message(w.db, (w.host, w.b)[i % 2], w.rid, f"m{i}")["seq"])
    assert seqs == [1, 2, 3, 4]
    assert w.db.get(WatchRoom, w.rid).last_msg_seq == 4
    assert types(drain(w.s["b"])).count("room.message") == 4
    assert types(drain(w.s["host"])).count("room.message") == 4
    assert drain(w.s["c"]) == [] and drain(w.s["out"]) == []        # invitee, outsider


def test_list_after_seq_and_limit(w):
    for i in range(7):
        room_limits.windows.reset()
        room_chat.send_message(w.db, w.host, w.rid, f"m{i}")
    page = room_chat.list_messages(w.db, w.b, w.rid, after_seq=2, limit=3)
    assert [m["seq"] for m in page["items"]] == [3, 4, 5] and page["last_seq"] == 7
    assert [m["body"] for m in room_chat.list_messages(w.db, w.b, w.rid, after_seq=5)["items"]] \
        == ["m5", "m6"]


def test_snapshot_carries_the_last_50_messages(w):
    room = w.db.get(WatchRoom, w.rid)
    now = datetime.now(timezone.utc)
    for i in range(1, 61):
        w.db.add(RoomMessage(room_id=w.rid, seq=i, user_id=w.host.id, body=f"m{i}", created_at=now))
    room.last_msg_seq = 60
    w.db.commit()
    snap = rooms.get_snapshot(w.db, w.b, w.rid)
    assert [m["seq"] for m in snap["chat"]["messages"]] == list(range(11, 61))
    assert snap["chat"]["last_seq"] == 60
    assert "chat" in rooms.join_room(w.db, w.b, w.rid)
    # a command reply stays small
    assert "chat" not in rooms.apply_command(w.db, w.host, w.rid, str(uuid.uuid4()), "play")


def test_sending_counts_as_room_activity(w):
    row = w.db.get(WatchRoom, w.rid)
    row.last_activity_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    w.db.commit()
    room_chat.send_message(w.db, w.b, w.rid, "still here")
    assert rooms._utc(w.db.get(WatchRoom, w.rid).last_activity_at).year > 2000


# ---- tombstones --------------------------------------------------------------------
def test_sender_delete_is_a_tombstone_that_clears_the_body_and_fans_out(w):
    m = room_chat.send_message(w.db, w.b, w.rid, "secret words")
    drain(w.s["host"])
    room_chat.delete_own_message(w.db, w.b, w.rid, uuid.UUID(m["id"]))
    row = w.db.get(RoomMessage, uuid.UUID(m["id"]))
    assert row.body == "" and row.deleted_at is not None and row.deleted_by == w.b.id
    ev = drain(w.s["host"])
    assert types(ev) == ["room.message_deleted"]
    assert ev[0].data == {"room_id": str(w.rid), "id": m["id"], "seq": m["seq"]}
    item = room_chat.list_messages(w.db, w.host, w.rid)["items"][0]
    assert item["deleted"] is True and item["body"] == "" and item["seq"] == m["seq"]
    # idempotent: a second delete changes nothing and sends nothing
    room_chat.delete_own_message(w.db, w.b, w.rid, uuid.UUID(m["id"]))
    assert drain(w.s["host"]) == []


def test_only_the_sender_deletes_and_the_host_cannot_edit_chat(w):
    m = room_chat.send_message(w.db, w.b, w.rid, "mine")
    with pytest.raises(rooms.RoomError) as e:
        room_chat.delete_own_message(w.db, w.host, w.rid, uuid.UUID(m["id"]))
    assert (e.value.status, e.value.code) == (403, "not_sender")
    assert w.db.get(RoomMessage, uuid.UUID(m["id"])).body == "mine"


# ---- IDOR and membership (10.2) -------------------------------------------------------
def test_non_member_read_by_room_id_is_404_like_an_unknown_room(w):
    room_chat.send_message(w.db, w.host, w.rid, "members only")
    for who in (w.out, w.c):                                         # outsider, invitee
        for fn, args in ((room_chat.list_messages, ()), (room_chat.send_message, ("x",)),
                         (room_chat.send_reaction, ("heart",))):
            room_limits.windows.reset()
            with pytest.raises(rooms.RoomError) as e:
                fn(w.db, who, w.rid, *args)
            assert (e.value.status, e.value.code) == (404, "room_not_found"), (who, fn)
    with pytest.raises(rooms.RoomError) as e:
        room_chat.list_messages(w.db, w.b, uuid.uuid4())
    assert (e.value.status, e.value.code) == (404, "room_not_found")


def test_a_message_id_from_another_room_is_404(w):
    h2, m2 = mk_user(w.db, "h2"), mk_user(w.db, "m2")
    r2 = uuid.UUID(rooms.create_room(w.db, h2, w.mf.id)["room"]["id"])
    other = room_chat.send_message(w.db, h2, r2, "room two")
    mine = room_chat.send_message(w.db, w.b, w.rid, "room one")
    # b is the sender of `mine` only; the r2 id through b's room is unknown
    with pytest.raises(rooms.RoomError) as e:
        room_chat.delete_own_message(w.db, w.b, w.rid, uuid.UUID(other["id"]))
    assert (e.value.status, e.value.code) == (404, "message_not_found")
    with pytest.raises(rooms.RoomError) as e:
        room_chat.delete_own_message(w.db, w.b, r2, uuid.UUID(mine["id"]))
    assert (e.value.status, e.value.code) == (404, "room_not_found")
    assert w.db.get(RoomMessage, uuid.UUID(other["id"])).body == "room two"
    del m2


def test_a_member_who_lost_access_cannot_read_chat(w):
    from tests.rooms_support import hide_library, mk_library

    lib = mk_library(w.db)
    w.mf.library_id = lib.id
    w.db.commit()
    hide_library(w.db, w.b, lib)
    with pytest.raises(rooms.RoomError) as e:
        room_chat.list_messages(w.db, w.b, w.rid)
    assert e.value.status == 404


def test_ended_room_chat_is_not_readable_by_members(w):
    room_chat.send_message(w.db, w.b, w.rid, "bye")
    rooms.end_room(w.db, w.host, w.rid)
    with pytest.raises(rooms.RoomError) as e:
        room_chat.list_messages(w.db, w.b, w.rid)
    assert e.value.status == 404


# ---- cap (A6), rate limits (section 8) ------------------------------------------------
def _fill(w, n):
    now = datetime.now(timezone.utc)
    for i in range(1, n + 1):
        w.db.add(RoomMessage(room_id=w.rid, seq=i, user_id=w.host.id, body=f"m{i}", created_at=now))
    w.db.get(WatchRoom, w.rid).last_msg_seq = n
    w.db.commit()


def test_the_2001st_message_is_refused_and_nothing_is_deleted(w):
    _fill(w, 2000)
    with pytest.raises(rooms.RoomError) as e:
        room_chat.send_message(w.db, w.b, w.rid, "one too many")
    assert (e.value.status, e.value.code) == (409, "chat_full")
    first = w.db.scalar(select(RoomMessage).where(RoomMessage.room_id == w.rid, RoomMessage.seq == 1))
    assert first is not None and first.body == "m1"
    assert w.db.get(WatchRoom, w.rid).last_msg_seq == 2000          # no seq spent on a refusal
    # deleting one message frees one place (tombstones are not counted)
    first.deleted_at = datetime.now(timezone.utc)
    first.body = ""
    w.db.commit()
    assert room_chat.send_message(w.db, w.b, w.rid, "fits now")["seq"] == 2001
    with pytest.raises(rooms.RoomError):
        room_chat.send_message(w.db, w.b, w.rid, "full again")


def test_message_rate_limits_5_per_10s_and_30_per_minute(w, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(room_limits.windows, "_clock", lambda: t[0])
    for i in range(5):
        room_chat.send_message(w.db, w.b, w.rid, f"m{i}")
    with pytest.raises(room_limits.RateLimited) as e:
        room_chat.send_message(w.db, w.b, w.rid, "sixth")
    assert e.value.retry_after == 10
    room_chat.send_message(w.db, w.host, w.rid, "the host is not limited by b")
    t[0] += 10.0
    room_chat.send_message(w.db, w.b, w.rid, "window moved on")


def test_message_rate_limit_30_per_minute_on_its_own(w, monkeypatch):
    """5 per 10 s nearly implies 30 per minute, so the long window is checked with the
    short one widened: it must still refuse the 31st send inside one minute."""
    t = [1000.0]
    monkeypatch.setattr(room_limits.windows, "_clock", lambda: t[0])
    monkeypatch.setattr(room_chat, "MESSAGES_SHORT", (1000, 10.0))
    for i in range(30):
        room_chat.send_message(w.db, w.b, w.rid, f"m{i}")
        t[0] += 1.0
    with pytest.raises(room_limits.RateLimited) as e:
        room_chat.send_message(w.db, w.b, w.rid, "31st in the minute")
    assert e.value.retry_after == 30
    assert w.db.get(WatchRoom, w.rid).last_msg_seq == 30
    t[0] += 30.0
    room_chat.send_message(w.db, w.b, w.rid, "a minute after the first")


def test_reactions_allowlist_rate_limit_and_not_stored(w, monkeypatch):
    t = [50.0]
    monkeypatch.setattr(room_limits.windows, "_clock", lambda: t[0])
    for emoji in ("heart", "laugh", "wow"):
        room_chat.send_reaction(w.db, w.b, w.rid, emoji)
    ev = [e for e in drain(w.s["host"]) if e.type == "room.reaction"]
    assert [e.data["emoji_id"] for e in ev] == ["heart", "laugh", "wow"]
    assert ev[0].data["user_id"] == str(w.b.id) and set(ev[0].data) == {
        "room_id", "user_id", "emoji_id", "server_ms"}
    with pytest.raises(room_limits.RateLimited):
        room_chat.send_reaction(w.db, w.b, w.rid, "fire")
    t[0] += 5.0
    room_chat.send_reaction(w.db, w.b, w.rid, "fire")
    with pytest.raises(rooms.RoomError) as e:
        room_chat.send_reaction(w.db, w.host, w.rid, "<b>poo</b>")
    assert (e.value.status, e.value.code) == (422, "unknown_reaction")
    assert w.db.scalar(select(RoomMessage.id)) is None
    assert drain(w.s["c"]) == [] and drain(w.s["out"]) == []
    assert set(room_chat.REACTIONS) == {"heart", "laugh", "wow", "clap", "fire", "sad",
                                        "thumbs_up", "eyes"}


def test_chat_is_off_with_the_feature(w):
    from tests.rooms_support import disable_rooms

    disable_rooms(w.db)
    for fn, args in ((room_chat.send_message, ("x",)), (room_chat.list_messages, ()),
                     (room_chat.send_reaction, ("heart",))):
        with pytest.raises(rooms.RoomError) as e:
            fn(w.db, w.b, w.rid, *args)
        assert (e.value.status, e.value.code) == (404, "feature_disabled")


# ---- HTTP ------------------------------------------------------------------------------
def test_routes_send_list_delete_react(http):
    w = http
    url = f"/api/rooms/{w.rid}/messages"
    r = w.client.post(url, headers=w.h["b"], json={"body": "  hello\u202e  "})
    assert r.status_code == 201 and r.json()["body"] == "hello" and r.json()["seq"] == 1
    got = w.client.get(url + "?after_seq=0&limit=10", headers=w.h["host"])
    assert got.status_code == 200 and [m["body"] for m in got.json()["items"]] == ["hello"]
    assert w.client.delete(f"{url}/{r.json()['id']}", headers=w.h["host"]).status_code == 403
    assert w.client.delete(f"{url}/{r.json()['id']}", headers=w.h["b"]).status_code == 204
    assert w.client.delete(f"{url}/{uuid.uuid4()}", headers=w.h["b"]).status_code == 404
    rx = w.client.post(f"/api/rooms/{w.rid}/reactions", headers=w.h["b"], json={"emoji_id": "clap"})
    assert rx.status_code == 204


def test_routes_refuse_bad_bodies(http):
    w = http
    url = f"/api/rooms/{w.rid}/messages"
    for bad in ({}, {"body": 5}, {"body": None}, {"body": "x", "extra": 1}, {"body": ["x"]}):
        assert w.client.post(url, headers=w.h["b"], json=bad).status_code == 422, bad
    r = w.client.post(url, headers=w.h["b"], json={"body": "\u200b \n "})
    assert (r.status_code, r.json()) == (422, {"detail": "message_empty"})
    r = w.client.post(url, headers=w.h["b"], json={"body": "y" * 501})
    assert (r.status_code, r.json()) == (422, {"detail": "message_too_long"})
    r = w.client.post(url, headers=w.h["b"], json={"body": "z" * 10_000})
    assert r.status_code == 413                                       # the 4 KB body cap first
    for bad in ({"emoji_id": "skull"}, {"emoji_id": "<img>"}, {}, {"emoji_id": "heart", "x": 1}):
        assert w.client.post(f"/api/rooms/{w.rid}/reactions", headers=w.h["b"],
                             json=bad).status_code == 422, bad
    for q in ("limit=0", "limit=101", "after_seq=-1", "limit=x"):
        assert w.client.get(f"{url}?{q}", headers=w.h["b"]).status_code == 422, q


def test_rate_limit_is_a_429_with_retry_after(http):
    w = http
    url = f"/api/rooms/{w.rid}/messages"
    for i in range(5):
        assert w.client.post(url, headers=w.h["b"], json={"body": f"m{i}"}).status_code == 201
    r = w.client.post(url, headers=w.h["b"], json={"body": "m6"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_member_message_routes_are_404_for_an_admin_and_an_outsider(http):
    w = http
    m = w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h["b"], json={"body": "x"}).json()
    for who in ("admin", "out", "c"):
        assert w.client.get(f"/api/rooms/{w.rid}/messages", headers=w.h[who]).status_code == 404
        assert w.client.delete(f"/api/rooms/{w.rid}/messages/{m['id']}",
                               headers=w.h[who]).status_code == 404, who
        assert w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h[who],
                             json={"body": "x"}).status_code == 404
    assert w.db.get(RoomMessage, uuid.UUID(m["id"])).body == "x"


# ---- Fix round 1: authorize before the rate limit (Checker B3b), tombstone defence (M5) ----
def _slots(user):
    """How many rate-limit slots this user has consumed, across every chat window."""
    return sum(len(q) for (name, key), q in room_limits.windows._hits.items()
               if key == str(user.id))


def test_repeated_outsider_sends_and_reactions_stay_404_and_spend_no_slot(w):
    """A valid message or reaction from a non-member is 404 every time, never 429: the
    membership check runs before a rate-limit slot is taken."""
    room_limits.windows.reset()
    for who in (w.out, w.c):                                         # outsider, invitee
        for i in range(40):
            for fn, args in ((room_chat.send_message, (f"valid {i}",)),
                             (room_chat.send_reaction, ("heart",))):
                with pytest.raises(rooms.RoomError) as e:
                    fn(w.db, who, w.rid, *args)
                assert (e.value.status, e.value.code) == (404, "room_not_found"), (who, i, fn)
        assert _slots(who) == 0
    # the member's own limits are untouched by the refusals above
    for i in range(5):
        room_chat.send_message(w.db, w.b, w.rid, f"m{i}")
    with pytest.raises(room_limits.RateLimited):
        room_chat.send_message(w.db, w.b, w.rid, "sixth")


def test_repeated_outsider_http_is_404_not_429(http):
    w = http
    room_limits.windows.reset()
    for who in ("out", "c", "admin"):
        for i in range(12):
            r = w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h[who],
                              json={"body": f"valid {i}"})
            assert r.status_code == 404, (who, i, r.status_code)
            r = w.client.post(f"/api/rooms/{w.rid}/reactions", headers=w.h[who],
                              json={"emoji_id": "heart"})
            assert r.status_code == 404, (who, i, r.status_code)
    # members are still limited (429 with Retry-After) after the same traffic
    for i in range(5):
        assert w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h["b"],
                             json={"body": f"m{i}"}).status_code == 201
    r = w.client.post(f"/api/rooms/{w.rid}/messages", headers=w.h["b"], json={"body": "m6"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_a_stored_body_on_a_tombstoned_row_is_never_served(http):
    """Defence in depth: tombstoning clears the stored body, but if a row is ever
    deleted with a body still in the column (an old row, a manual edit), every
    serializer still hides it: member list, snapshot, admin read."""
    w = http
    m = room_chat.send_message(w.db, w.b, w.rid, "must not leak")
    row = w.db.get(RoomMessage, uuid.UUID(m["id"]))
    row.deleted_at = datetime.now(timezone.utc)          # deleted, but the body stays
    row.deleted_by = w.b.id
    w.db.commit()
    assert w.db.get(RoomMessage, uuid.UUID(m["id"])).body == "must not leak"
    listed = room_chat.list_messages(w.db, w.host, w.rid)["items"]
    snap = rooms.get_snapshot(w.db, w.host, w.rid)["chat"]["messages"]
    admin = room_chat.admin_messages(w.db, w.admin, w.rid)["items"]
    for items in (listed, snap, admin):
        assert len(items) == 1 and items[0]["deleted"] is True
        assert items[0]["body"] == "", items
        assert "must not leak" not in repr(items)
