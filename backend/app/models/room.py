"""Watch Together rooms: a room (one media file, one host, persisted playback
state) and its members (migration 0038), and the room's chat messages (0039)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models._mixins import UUIDPKMixin

ROOM_OPEN = "open"
ROOM_ENDED = "ended"

MEMBER_INVITED = "invited"
MEMBER_JOINED = "joined"
MEMBER_LEFT = "left"
MEMBER_DECLINED = "declined"
MEMBER_REMOVED = "removed"


class WatchRoom(UUIDPKMixin, Base):
    __tablename__ = "watch_rooms"

    host_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # A deleted file ends the room (the ticker sees NULL and ends it `media_gone`).
    media_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_files.id", ondelete="SET NULL"),
    )
    media_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    state: Mapped[str] = mapped_column(String(8), nullable=False, default=ROOM_OPEN)
    ended_reason: Mapped[Optional[str]] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    everyone_controls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_members: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    # Playback (section 3.2). Times are server wall-clock milliseconds.
    rev: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    playing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    anchor_pos_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    anchor_server_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    hold_reason: Mapped[Optional[str]] = mapped_column(String(16))
    hold_since_ms: Mapped[Optional[int]] = mapped_column(BigInteger)
    # Chat order (`room_messages`, 0039): bumped only by one atomic
    # UPDATE ... RETURNING in the same transaction as the message insert.
    last_msg_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index(
            "uq_watch_rooms_host_open", "host_user_id", unique=True,
            postgresql_where=text("state = 'open'"), sqlite_where=text("state = 'open'"),
        ),
    )


class RoomMember(UUIDPKMixin, Base):
    __tablename__ = "room_members"

    room_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("watch_rooms.id", ondelete="CASCADE"), nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    can_control: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invited_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    invited_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    joined_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    left_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("room_id", "user_id", name="uq_room_members_room_user"),
        Index(
            "uq_room_members_one_joined", "user_id", unique=True,
            postgresql_where=text("status = 'joined'"), sqlite_where=text("status = 'joined'"),
        ),
        Index("ix_room_members_user_status", "user_id", "status"),
    )



class RoomMessage(UUIDPKMixin, Base):
    """One chat line. `seq` is the room's `last_msg_seq` taken by the atomic
    UPDATE ... RETURNING in the insert transaction (`services/room_chat.py`).
    A delete is a tombstone: `deleted_at` and `deleted_by` set, `body` emptied.
    Nothing deletes rows on a schedule (Q5); an admin room delete cascades."""
    __tablename__ = "room_messages"

    room_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("watch_rooms.id", ondelete="CASCADE"), nullable=False,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )

    __table_args__ = (
        UniqueConstraint("room_id", "seq", name="uq_room_messages_room_seq"),
        CheckConstraint("length(body) <= 2000", name="ck_room_messages_body_len"),
    )
