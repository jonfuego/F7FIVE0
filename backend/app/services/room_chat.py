"""Watch Together chat and reactions (spec section 7, amendments A6).

Text only. A body is cleaned by `clean_body` and stored as cleaned; the sender's
display name comes from the users table at read time through `clean_name`, never
from the client. Order is a per-room `seq` taken from `watch_rooms.last_msg_seq`
by one atomic `UPDATE ... RETURNING` in the same transaction as the insert
(`_next_seq`), so it is total and gapless per room without relying on the room
lock.

Nothing deletes chat on a schedule (Q5). What removes a body: the sender (own
message), an admin (any message), both as a tombstone (`deleted_at`,
`deleted_by`, body emptied, `room.message_deleted` to the members), and an admin
deleting a whole ended room (hard delete). At 2000 live messages a room's next
send is refused with 409 `chat_full`; nothing is removed to make room.

Logs carry ids and counts only: never a body, a display name or a title.
"""
from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models.room import ROOM_OPEN, RoomMember, RoomMessage, RoomQueueItem, WatchRoom
from app.models.user import User
from app.services import room_limits, rooms
from app.services.room_text import _STRIPPED, clean_name

log = logging.getLogger("f7five0.rooms.chat")

BODY_MAX_CHARS = 500
BODY_MAX_BYTES = 2000
MAX_LIVE_MESSAGES = 2000           # per room, tombstones not counted (A6)
PAGE_MAX = 100
SNAPSHOT_MESSAGES = 50

MESSAGES_SHORT = (5, 10.0)         # per user
MESSAGES_LONG = (30, 60.0)         # per user
REACTIONS_RATE = (3, 5.0)          # per user

# Fixed allowlist; clients map an id to a glyph locally. Nothing the client
# types travels through the reaction path.
REACTIONS = ("heart", "laugh", "wow", "clap", "fire", "sad", "thumbs_up", "eyes")

_NEWLINES = re.compile(r"\r\n|[\r\u2028\u2029\u0085]")
_LF_RUNS = re.compile(r"[ \t]*\n[\s]*")


class BodyError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def clean_body(text: object) -> str:
    """NFC; CR, CRLF and Unicode line separators become LF; every other control
    character removed; bidi override/isolate and zero-width characters removed
    (the `room_text` set); a run of newlines (with the blanks around it) becomes
    one LF; trimmed. Raises BodyError `message_empty` or `message_too_long`
    (more than 500 code points or 2000 UTF-8 bytes after cleaning)."""
    if not isinstance(text, str):
        raise BodyError("message_empty")
    s = unicodedata.normalize("NFC", text)
    s = _NEWLINES.sub("\n", s)
    s = "".join(ch for ch in s if ord(ch) not in _STRIPPED
                and (ch == "\n" or unicodedata.category(ch) != "Cc"))
    s = _LF_RUNS.sub("\n", s).strip()
    if not s:
        raise BodyError("message_empty")
    if len(s) > BODY_MAX_CHARS or len(s.encode("utf-8")) > BODY_MAX_BYTES:
        raise BodyError("message_too_long")
    return s


def _iso(dt: Optional[datetime]) -> Optional[str]:
    dt = rooms._utc(dt)
    return dt.isoformat() if dt is not None else None


def message_payload(room_id: Any, msg: RoomMessage, sender: Optional[User]) -> dict:
    deleted = msg.deleted_at is not None
    return {
        "room_id": str(room_id),
        "id": str(msg.id),
        "seq": int(msg.seq),
        "user_id": str(msg.user_id) if msg.user_id else None,
        "display_name": clean_name(sender.display_name if sender is not None else None),
        "body": "" if deleted else msg.body,
        "created_at": _iso(msg.created_at),
        "deleted": deleted,
    }


def _page(db: Session, room_id: Any, after_seq: int, limit: int) -> list[dict]:
    rows = db.execute(
        select(RoomMessage, User).outerjoin(User, User.id == RoomMessage.user_id)
        .where(RoomMessage.room_id == room_id, RoomMessage.seq > after_seq)
        .order_by(RoomMessage.seq).limit(limit)
    ).all()
    return [message_payload(room_id, m, u) for m, u in rows]


def recent(db: Session, room: WatchRoom, count: int = SNAPSHOT_MESSAGES) -> dict:
    """The last `count` messages (oldest first) for a snapshot, and the room's seq."""
    rows = db.execute(
        select(RoomMessage, User).outerjoin(User, User.id == RoomMessage.user_id)
        .where(RoomMessage.room_id == room.id)
        .order_by(RoomMessage.seq.desc()).limit(count)
    ).all()
    items = [message_payload(room.id, m, u) for m, u in reversed(rows)]
    return {"messages": items, "last_seq": _room_seq(db, room.id)}


def _room_seq(db: Session, room_id: Any) -> int:
    return int(db.scalar(select(WatchRoom.last_msg_seq).where(WatchRoom.id == room_id)) or 0)


def _next_seq(db: Session, room_id: Any) -> int:
    """The one way a seq is taken: an atomic increment that returns the new value,
    in the caller's transaction. Never read-then-write."""
    return int(db.execute(
        update(WatchRoom).where(WatchRoom.id == room_id)
        .values(last_msg_seq=WatchRoom.last_msg_seq + 1)
        .returning(WatchRoom.last_msg_seq)
        .execution_options(synchronize_session=False)
    ).scalar_one())


def _live_count(db: Session, room_id: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(RoomMessage).where(
        RoomMessage.room_id == room_id, RoomMessage.deleted_at.is_(None))) or 0)


def _bad_body(exc: BodyError) -> rooms.RoomError:
    return rooms.RoomError(422, exc.code)


# ---- member routes ----------------------------------------------------------------
def send_message(db: Session, user: User, room_id: uuid.UUID, body: object) -> dict:
    rooms.require_enabled(db)
    try:
        text = clean_body(body)
    except BodyError as exc:
        raise _bad_body(exc)
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room, _m = rooms._require_member(db, rt, row, user, out)
        # Authorize first (non-member is a 404 whatever the traffic), then spend the
        # rate-limit slots: an outsider can never burn a slot or read a 429.
        room_limits.hit("msg_short", str(user.id), MESSAGES_SHORT)
        room_limits.hit("msg_long", str(user.id), MESSAGES_LONG)
        if _live_count(db, room.id) >= MAX_LIVE_MESSAGES:
            raise rooms.RoomError(409, "chat_full")
        seq = _next_seq(db, room.id)
        msg = RoomMessage(id=uuid.uuid4(), room_id=room.id, seq=seq, user_id=user.id,
                          body=text, created_at=rooms.utcnow())
        db.add(msg)
        room.last_activity_at = rooms.utcnow()
        db.flush()
        payload = message_payload(room.id, msg, user)
        out.to(rooms._joined_ids(db, room.id), "room.message", payload)
        db.commit()
    out.flush()
    log.info("room %s message seq %d", room_id, seq)
    return payload


def list_messages(db: Session, user: User, room_id: uuid.UUID, after_seq: int = 0,
                  limit: int = SNAPSHOT_MESSAGES) -> dict:
    rooms.require_enabled(db)
    limit = max(1, min(int(limit), PAGE_MAX))
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room, _m = rooms._require_member(db, rt, row, user, out)
        items = _page(db, room.id, max(0, int(after_seq)), limit)
        last = _room_seq(db, room.id)
        db.commit()
    return {"items": items, "last_seq": last}


def _tombstone(db: Session, msg: RoomMessage, by: User) -> bool:
    if msg.deleted_at is not None:
        return False
    msg.deleted_at = rooms.utcnow()
    msg.deleted_by = by.id
    msg.body = ""
    db.flush()
    return True


def _message_in(db: Session, room_id: Any, message_id: Any) -> Optional[RoomMessage]:
    """A message is only ever loaded together with its room id: an id from another
    room is the same 404 as an unknown one (10.2)."""
    return db.scalar(select(RoomMessage).where(
        RoomMessage.id == message_id, RoomMessage.room_id == room_id))


def delete_own_message(db: Session, user: User, room_id: uuid.UUID,
                       message_id: uuid.UUID) -> None:
    rooms.require_enabled(db)
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room, _m = rooms._require_member(db, rt, row, user, out)
        msg = _message_in(db, room.id, message_id)
        if msg is None:
            raise rooms.RoomError(404, "message_not_found")
        if msg.user_id != user.id:
            raise rooms.RoomError(403, "not_sender")
        if _tombstone(db, msg, user):
            out.to(rooms._joined_ids(db, room.id), "room.message_deleted",
                   {"room_id": str(room.id), "id": str(msg.id), "seq": int(msg.seq)})
        db.commit()
    out.flush()


def send_reaction(db: Session, user: User, room_id: uuid.UUID, emoji_id: str) -> None:
    rooms.require_enabled(db)
    if emoji_id not in REACTIONS:
        raise rooms.RoomError(422, "unknown_reaction")
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room, _m = rooms._require_member(db, rt, row, user, out)
        room_limits.hit("reaction", str(user.id), REACTIONS_RATE)   # after authorization
        out.to(rooms._joined_ids(db, room.id), "room.reaction",
               {"room_id": str(room.id), "user_id": str(user.id), "emoji_id": emoji_id,
                "server_ms": rooms.clock_ms()})
        db.commit()
    out.flush()


# ---- admin (Q6): every read and delete is one audit line, ids and counts only -------
def _admin_room(db: Session, room_id: Any) -> WatchRoom:
    row = db.get(WatchRoom, room_id)
    if row is None:
        raise rooms.RoomError(404, "room_not_found")
    return row


def admin_messages(db: Session, admin: User, room_id: uuid.UUID, after_seq: int = 0,
                   limit: int = PAGE_MAX) -> dict:
    room = _admin_room(db, room_id)
    limit = max(1, min(int(limit), PAGE_MAX))
    items = _page(db, room.id, max(0, int(after_seq)), limit)
    last = _room_seq(db, room.id)
    db.commit()
    log.info("room_admin_read admin_id=%s room_id=%s count=%d", admin.id, room.id, len(items))
    return {"items": items, "last_seq": last}


def admin_delete_message(db: Session, admin: User, room_id: uuid.UUID,
                         message_id: uuid.UUID) -> None:
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        if row is None:
            raise rooms.RoomError(404, "room_not_found")
        msg = _message_in(db, row.id, message_id)
        if msg is None:
            raise rooms.RoomError(404, "message_not_found")
        changed = _tombstone(db, msg, admin)
        if changed and row.state == ROOM_OPEN:
            out.to(rooms._joined_ids(db, row.id), "room.message_deleted",
                   {"room_id": str(row.id), "id": str(msg.id), "seq": int(msg.seq)})
        db.commit()
    out.flush()
    log.info("room_admin_delete admin_id=%s room_id=%s message_id=%s count=%d",
             admin.id, room_id, message_id, 1 if changed else 0)


def admin_delete_room(db: Session, admin: User, room_id: uuid.UUID) -> None:
    """Hard delete of one ENDED room with its members and messages (A6). An open
    room is 409 `room_open` (end it first). The child rows are deleted explicitly in
    the same transaction as well as by the CASCADE foreign keys."""
    with rooms.room_lock(db, room_id) as (rt, row):
        if row is None:
            raise rooms.RoomError(404, "room_not_found")
        if row.state == ROOM_OPEN:
            raise rooms.RoomError(409, "room_open")
        count = int(db.scalar(select(func.count()).select_from(RoomMessage).where(
            RoomMessage.room_id == row.id)) or 0)
        db.execute(delete(RoomMessage).where(RoomMessage.room_id == row.id))
        db.execute(delete(RoomQueueItem).where(RoomQueueItem.room_id == row.id))
        db.execute(delete(RoomMember).where(RoomMember.room_id == row.id))
        db.delete(row)
        db.commit()
    rooms.forget_runtime(room_id)
    log.info("room_admin_room_delete admin_id=%s room_id=%s message_count=%d",
             admin.id, room_id, count)
