"""watch together: music room queue

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-26

Adds `room_queue_items` (a music room's shared queue, unique `(room_id, position)`,
CASCADE with the room, the file and the adder SET NULL) and two columns on
`watch_rooms`: `queue_rev` (the queue's own revision counter) and
`queue_current_id` (the playing item, no foreign key: set and cleared only by the
queue service in the item's own transaction). Additive, no data step.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0040"
down_revision: Union[str, None] = "0039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("watch_rooms") as batch:
        batch.add_column(sa.Column("queue_rev", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("queue_current_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_table(
        "room_queue_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("watch_rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("media_file_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("added_by", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_id", "position", name="uq_room_queue_items_room_position"),
    )


def downgrade() -> None:
    op.drop_table("room_queue_items")
    with op.batch_alter_table("watch_rooms") as batch:
        batch.drop_column("queue_current_id")
        batch.drop_column("queue_rev")
