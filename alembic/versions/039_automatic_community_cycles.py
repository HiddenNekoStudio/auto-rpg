"""Persist locks and schedule state for generated seasons and events.

Revision ID: 039_automatic_community_cycles
Revises: 038_gameplay_expansion
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "039_automatic_community_cycles"
down_revision: str | None = "038_gameplay_expansion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "community_schedule",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_auto_event_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.execute("INSERT INTO community_schedule (id, last_auto_event_at) VALUES (1, 0)")


def downgrade() -> None:
    op.drop_table("community_schedule")
