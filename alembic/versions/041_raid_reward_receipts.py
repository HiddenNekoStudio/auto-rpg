"""Track completion of idempotent world raid awards.

Revision ID: 041_raid_reward_receipts
Revises: 040_progression_and_rewards
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "041_raid_reward_receipts"
down_revision: str | None = "040_progression_and_rewards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("raid_bosses", sa.Column("rewards_processed_at", sa.BigInteger(), nullable=False, server_default="0"))
    op.execute("UPDATE raid_bosses SET rewards_processed_at=CASE WHEN spawned_at>0 THEN spawned_at ELSE 1 END "
               "WHERE status='defeated'")


def downgrade() -> None:
    op.drop_column("raid_bosses", "rewards_processed_at")
