"""Logs (spec section 7, Sentinel S6): room ids and counts only. No message body, no
display name, no title, no stream URL appears in any log record written while chat,
reactions and admin moderation run."""
from __future__ import annotations

import logging
import uuid

from app.services import room_chat, room_limits, rooms

from tests.rooms_support import drain, enable_rooms, mk_movie_file, mk_user, open_stream

SECRETS = ("BODY-canary-7731", "NAME-canary-5512", "TITLE-canary-9904", "/api/stream")


def test_no_body_name_or_title_in_any_log_record(db_session, caplog):
    db = db_session
    caplog.set_level(logging.DEBUG)
    enable_rooms(db)
    mf = mk_movie_file(db, title="TITLE-canary-9904", duration_sec=600)
    host = mk_user(db, "host", display_name="NAME-canary-5512 host")
    b = mk_user(db, "bee", display_name="NAME-canary-5512 bee")
    admin = mk_user(db, "admin", role="admin")
    rid = uuid.UUID(rooms.create_room(db, host, mf.id)["room"]["id"])
    rooms.invite(db, host, rid, [b.id])
    rooms.join_room(db, b, rid)
    s, _cid = open_stream(b)
    sent = []
    for who in (host, b):
        room_limits.windows.reset()
        sent.append(room_chat.send_message(db, who, rid, "BODY-canary-7731 hello"))
    room_chat.list_messages(db, b, rid)
    room_chat.send_reaction(db, b, rid, "heart")
    room_chat.delete_own_message(db, b, rid, uuid.UUID(sent[1]["id"]))
    room_chat.admin_messages(db, admin, rid)
    room_chat.admin_delete_message(db, admin, rid, uuid.UUID(sent[0]["id"]))
    rooms.end_room(db, host, rid)
    room_chat.admin_delete_room(db, admin, rid)
    drain(s)
    text = "\n".join(r.getMessage() + " " + repr(r.args) for r in caplog.records)
    assert "room_admin_read" in text and "room_admin_delete" in text \
        and "room_admin_room_delete" in text                         # the log did run
    for secret in SECRETS:
        assert secret not in text, secret
