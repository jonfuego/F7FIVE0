"""sessions.family_id: which sign-in a refresh token chain started from

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-18

Adds:
  - sessions.family_id (nullable UUID, indexed). A login starts a family; every
    rotation (and the one grace acceptance) copies it to the successor row, so
    refresh-token reuse can end that one chain instead of every session the
    user has. Rows written before this migration keep NULL: their chain links
    were never stored, so reuse of such a token still ends every session of
    the user, as before.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0034"
down_revision: Union[str, None] = "0033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("family_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_sessions_family_id", "sessions", ["family_id"])


def downgrade() -> None:
    op.drop_index("ix_sessions_family_id", table_name="sessions")
    op.drop_column("sessions", "family_id")
