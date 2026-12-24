"""requests.approved_at: when an admin (or an admin's own request) put it in Radarr/Sonarr

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-22

Adds requests.approved_at (nullable timestamp). A request approved more than three
days ago and not yet available is shown as "stuck". Rows already approved get the
upgrade time (the real approval time is not recorded), so none is flagged stuck on
the first day after the upgrade.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0036"
down_revision: Union[str, None] = "0035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "requests",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(sa.text(
        "UPDATE requests SET approved_at = CURRENT_TIMESTAMP WHERE status = 'approved'"
    ))


def downgrade() -> None:
    op.drop_column("requests", "approved_at")
