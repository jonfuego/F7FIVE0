"""watch together: chat messages

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-25

Adds `room_messages` (one row per chat line, ordered by a per-room `seq`). Additive,
no data step. The unique `(room_id, seq)` constraint is also the `(room_id, seq)`
index the reads use. Messages go with their room (ON DELETE CASCADE); a deleted
user leaves their lines with a NULL sender.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0039"
down_revision: Union[str, None] = "0038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "room_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("watch_rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("room_id", "seq", name="uq_room_messages_room_seq"),
        sa.CheckConstraint("length(body) <= 2000", name="ck_room_messages_body_len"),
    )


def downgrade() -> None:
    op.drop_table("room_messages")
