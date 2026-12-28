"""watch together: rooms and members

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-23

Adds `watch_rooms` (one media file, one host, persisted playback state) and
`room_members`. Both are additive. Two partial unique indexes carry the
invariants the service relies on: one open room per host, and one joined room per
user (a race loser gets an IntegrityError the service maps to 409).
Chat messages are migration 0039 (Range D).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0038"
down_revision: Union[str, None] = "0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "watch_rooms",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("host_user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_file_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("media_kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("state", sa.String(8), nullable=False, server_default="open"),
        sa.Column("ended_reason", sa.String(24), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("everyone_controls", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("max_members", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("playing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("anchor_pos_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("anchor_server_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("hold_reason", sa.String(16), nullable=True),
        sa.Column("hold_since_ms", sa.BigInteger(), nullable=True),
        sa.Column("last_msg_seq", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_watch_rooms_host_user_id", "watch_rooms", ["host_user_id"])
    op.create_index(
        "uq_watch_rooms_host_open", "watch_rooms", ["host_user_id"], unique=True,
        postgresql_where=sa.text("state = 'open'"), sqlite_where=sa.text("state = 'open'"),
    )

    op.create_table(
        "room_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("watch_rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("can_control", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("invited_by", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("room_id", "user_id", name="uq_room_members_room_user"),
    )
    op.create_index(
        "uq_room_members_one_joined", "room_members", ["user_id"], unique=True,
        postgresql_where=sa.text("status = 'joined'"), sqlite_where=sa.text("status = 'joined'"),
    )
    op.create_index("ix_room_members_user_status", "room_members", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_room_members_user_status", table_name="room_members")
    op.drop_index("uq_room_members_one_joined", table_name="room_members")
    op.drop_table("room_members")
    op.drop_index("uq_watch_rooms_host_open", table_name="watch_rooms")
    op.drop_index("ix_watch_rooms_host_user_id", table_name="watch_rooms")
    op.drop_table("watch_rooms")
