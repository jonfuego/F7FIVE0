"""track_audio_analysis.failure_count / failed_at: a recurring ffmpeg failure no longer holds the queue

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-22

Adds:
  - track_audio_analysis.failure_count (INTEGER NOT NULL DEFAULT 0): analyses of the current file that
    produced nothing, reset on a success. At 3 the automatic job marks the track failed and skips it.
  - track_audio_analysis.failed_at (nullable timestamp): when the last failure happened.
Existing rows get 0 and NULL, so nothing is failed until it fails again.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0035"
down_revision: Union[str, None] = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "track_audio_analysis",
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "track_audio_analysis",
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("track_audio_analysis", "failed_at")
    op.drop_column("track_audio_analysis", "failure_count")
