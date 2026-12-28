"""Watch Together routes, chat and reactions included. Spec section 5.

Everything is under `/api/rooms`, all behind `current_user`. A non-member gets 404,
never 403, so a room id does not confirm it exists. The body cap (4 KB, counted on
the bytes read) is `app/body_cap.py`, mounted in `main.py`. Errors are
`{"detail": "<code>"}` like the rest of the API.

Admin routes (`/api/admin/rooms`) are a second router at the bottom.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import (
    BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator,
    model_validator,
)
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin, current_user
from app.models.user import User, UserRole
from app.services import room_chat, room_queue, room_settings, rooms
from app.services import room_limits
from app.services.room_limits import MAX_QUEUE_ADD, RateLimited

router = APIRouter()
admin_router = APIRouter()

_MAX_POS_MS = 2 ** 40


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, RateLimited):
        return HTTPException(status_code=429, detail="rate_limited",
                             headers={"Retry-After": str(exc.retry_after)})
    assert isinstance(exc, rooms.RoomError)
    return HTTPException(status_code=exc.status, detail=exc.code, headers=exc.headers or None)


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (rooms.RoomError, RateLimited) as exc:
        raise _fail(exc)


def require_admin_hidden(user: Annotated[User, Depends(current_user)]) -> User:
    """Admin only, and a non-admin gets 404 (A6: the room delete does not admit the
    route exists). Anonymous, disabled and revoked callers are still refused by
    `current_user` with 401 first."""
    if user.role != UserRole.admin:
        raise HTTPException(status_code=404, detail="not_found")
    return user


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRoomBody(_Body):
    media_file_id: uuid.UUID
    start_sec: Optional[StrictInt] = Field(default=None, ge=0, le=_MAX_POS_MS // 1000)
    invite_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=8)


class InviteBody(_Body):
    user_ids: list[uuid.UUID] = Field(min_length=1, max_length=8)


class PatchRoomBody(_Body):
    everyone_controls: Optional[StrictBool] = None
    host_user_id: Optional[uuid.UUID] = None


class PatchMemberBody(_Body):
    can_control: StrictBool


class CommandBody(_Body):
    cmd_id: uuid.UUID
    type: Literal["play", "pause", "seek", "next"]
    pos_ms: Optional[StrictInt] = Field(default=None, ge=0, le=_MAX_POS_MS)


class SyncBody(_Body):
    client_id: uuid.UUID
    state: Literal["ready", "buffering", "catching_up"]
    has_player: StrictBool
    pos_ms: StrictInt = Field(ge=0, le=_MAX_POS_MS)
    rev: StrictInt = Field(ge=0)


class MessageBody(_Body):
    # The cleaner (`room_chat.clean_body`) enforces 500 code points / 2000 bytes;
    # this bound and the 4 KB body cap are the outer layers.
    body: StrictStr = Field(max_length=4000)


class QueueAddBody(_Body):
    """One file (`media_file_id`) or up to 50 (`media_file_ids`), never both."""
    media_file_id: Optional[uuid.UUID] = None
    media_file_ids: Optional[list[uuid.UUID]] = Field(default=None, min_length=1,
                                                      max_length=MAX_QUEUE_ADD)

    @model_validator(mode="after")
    def _one_form(self):
        if (self.media_file_id is None) == (self.media_file_ids is None):
            raise ValueError("send media_file_id or media_file_ids")
        return self

    def ids(self) -> list[uuid.UUID]:
        return [self.media_file_id] if self.media_file_id is not None else list(self.media_file_ids or [])


class QueueMoveBody(_Body):
    to_index: StrictInt = Field(ge=0, le=room_limits.MAX_QUEUE_ITEMS)


class ReactionBody(_Body):
    emoji_id: Literal[room_chat.REACTIONS]  # type: ignore[valid-type]


CurrentUser = Annotated[User, Depends(current_user)]
AfterSeq = Annotated[int, Query(ge=0, le=2 ** 31)]
Limit = Annotated[int, Query(ge=1, le=room_chat.PAGE_MAX)]
Db = Annotated[Session, Depends(get_db)]


# ---- static paths first: they must not be read as a room id --------------------------
@router.get("/people")
def list_people(user: CurrentUser, db: Db, media_file_id: Annotated[uuid.UUID, Query()]):
    return _run(rooms.people, db, user, media_file_id)


@router.get("/current")
def current_room(user: CurrentUser, db: Db):
    return _run(rooms.current_room, db, user)


@router.get("/invites")
def list_invites(user: CurrentUser, db: Db):
    return _run(rooms.list_invites, db, user)


@router.post("", status_code=201)
def create_room(body: CreateRoomBody, user: CurrentUser, db: Db):
    return _run(rooms.create_room, db, user, body.media_file_id, body.start_sec,
                body.invite_user_ids)


# ---- one room ----------------------------------------------------------------------
@router.get("/{room_id}")
def get_room(room_id: uuid.UUID, user: CurrentUser, db: Db):
    return _run(rooms.get_snapshot, db, user, room_id)


@router.post("/{room_id}/invites")
def invite(room_id: uuid.UUID, body: InviteBody, user: CurrentUser, db: Db):
    return _run(rooms.invite, db, user, room_id, body.user_ids)


@router.post("/{room_id}/join")
def join(room_id: uuid.UUID, user: CurrentUser, db: Db):
    return _run(rooms.join_room, db, user, room_id)


@router.post("/{room_id}/decline", status_code=204)
def decline(room_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    _run(rooms.decline, db, user, room_id)


@router.post("/{room_id}/leave", status_code=204)
def leave(room_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    _run(rooms.leave, db, user, room_id)


@router.post("/{room_id}/end", status_code=204)
def end(room_id: uuid.UUID, user: CurrentUser, db: Db) -> None:
    _run(rooms.end_room, db, user, room_id)


@router.patch("/{room_id}")
def patch_room(room_id: uuid.UUID, body: PatchRoomBody, user: CurrentUser, db: Db):
    return _run(rooms.patch_room, db, user, room_id,
                everyone_controls=body.everyone_controls, host_user_id=body.host_user_id)


@router.patch("/{room_id}/members/{user_id}")
def patch_member(room_id: uuid.UUID, user_id: uuid.UUID, body: PatchMemberBody,
                 user: CurrentUser, db: Db):
    return _run(rooms.set_member_control, db, user, room_id, user_id, body.can_control)


@router.post("/{room_id}/members/{user_id}/remove")
def remove_member(room_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUser, db: Db):
    return _run(rooms.remove_member, db, user, room_id, user_id)


@router.post("/{room_id}/commands")
def command(room_id: uuid.UUID, body: CommandBody, user: CurrentUser, db: Db):
    return _run(rooms.apply_command, db, user, room_id, str(body.cmd_id), body.type,
                body.pos_ms)


@router.post("/{room_id}/sync")
def sync(room_id: uuid.UUID, body: SyncBody, user: CurrentUser, db: Db):
    return _run(rooms.report_sync, db, user, room_id, client_id=str(body.client_id),
                state=body.state, has_player=body.has_player, pos_ms=body.pos_ms, rev=body.rev)


@router.post("/{room_id}/queue", status_code=201)
def queue_add(room_id: uuid.UUID, body: QueueAddBody, user: CurrentUser, db: Db):
    return _run(room_queue.add, db, user, room_id, body.ids())


@router.patch("/{room_id}/queue/{item_id}")
def queue_move(room_id: uuid.UUID, item_id: uuid.UUID, body: QueueMoveBody, user: CurrentUser,
               db: Db):
    return _run(room_queue.move, db, user, room_id, item_id, body.to_index)


@router.delete("/{room_id}/queue/{item_id}")
def queue_remove(room_id: uuid.UUID, item_id: uuid.UUID, user: CurrentUser, db: Db):
    return _run(room_queue.remove, db, user, room_id, item_id)


@router.get("/{room_id}/messages")
def list_messages(room_id: uuid.UUID, user: CurrentUser, db: Db, after_seq: AfterSeq = 0,
                  limit: Limit = room_chat.SNAPSHOT_MESSAGES):
    return _run(room_chat.list_messages, db, user, room_id, after_seq, limit)


@router.post("/{room_id}/messages", status_code=201)
def send_message(room_id: uuid.UUID, body: MessageBody, user: CurrentUser, db: Db):
    return _run(room_chat.send_message, db, user, room_id, body.body)


@router.delete("/{room_id}/messages/{message_id}", status_code=204)
def delete_message(room_id: uuid.UUID, message_id: uuid.UUID, user: CurrentUser,
                   db: Db) -> None:
    _run(room_chat.delete_own_message, db, user, room_id, message_id)


@router.post("/{room_id}/reactions", status_code=204)
def react(room_id: uuid.UUID, body: ReactionBody, user: CurrentUser, db: Db) -> None:
    _run(room_chat.send_reaction, db, user, room_id, body.emoji_id)


# ---- admin ----------------------------------------------------------------------------
class SettingsBody(_Body):
    enabled: Optional[StrictBool] = None
    max_members: Optional[StrictInt] = None

    @field_validator("max_members")
    @classmethod
    def _members(cls, v):
        lo, hi = room_settings.MAX_MEMBERS_BOUNDS
        if v is not None and not lo <= v <= hi:
            raise ValueError(f"max_members must be {lo} to {hi}")
        return v


def _settings_out(s: room_settings.RoomSettings) -> dict:
    return {"enabled": s.enabled, "max_members": s.max_members}


@admin_router.get("/settings")
def get_settings(_admin: Annotated[User, Depends(require_admin)], db: Db):
    return _settings_out(room_settings.get(db))


@admin_router.put("/settings")
def put_settings(body: SettingsBody, _admin: Annotated[User, Depends(require_admin)], db: Db):
    saved = room_settings.put(db, enabled=body.enabled, max_members=body.max_members)
    db.commit()
    room_settings.reset_cache()
    return _settings_out(saved)


@admin_router.get("")
def admin_list_rooms(_admin: Annotated[User, Depends(require_admin)], db: Db,
                     limit: Annotated[int, Query(ge=1, le=rooms.ADMIN_LIST_MAX)] = rooms.ADMIN_LIST_DEFAULT,
                     before: uuid.UUID | None = None):
    return rooms.admin_list(db, limit=limit, before=before)


@admin_router.post("/{room_id}/end", status_code=204)
def admin_end_room(room_id: uuid.UUID, _admin: Annotated[User, Depends(require_admin)],
                   db: Db) -> None:
    _run(rooms.admin_end, db, room_id)



@admin_router.delete("/{room_id}", status_code=204)
def admin_delete_room(room_id: uuid.UUID, admin: Annotated[User, Depends(require_admin_hidden)],
                      db: Db) -> None:
    _run(room_chat.admin_delete_room, db, admin, room_id)


@admin_router.get("/{room_id}/messages")
def admin_list_messages(room_id: uuid.UUID, admin: Annotated[User, Depends(require_admin)],
                        db: Db, after_seq: AfterSeq = 0, limit: Limit = room_chat.PAGE_MAX):
    return _run(room_chat.admin_messages, db, admin, room_id, after_seq, limit)


@admin_router.delete("/{room_id}/messages/{message_id}", status_code=204)
def admin_delete_message(room_id: uuid.UUID, message_id: uuid.UUID,
                         admin: Annotated[User, Depends(require_admin)], db: Db) -> None:
    _run(room_chat.admin_delete_message, db, admin, room_id, message_id)
