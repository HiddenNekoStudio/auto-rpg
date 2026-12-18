"""Make clan boss reward processing atomic and retry-safe.

Revision ID: 042_idempotent_clan_boss_rewards
Revises: 041_raid_reward_receipts
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "042_idempotent_clan_boss_rewards"
down_revision: str | None = "041_raid_reward_receipts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clan_bosses",
        sa.Column("rewards_processed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    # Older defeated bosses have already paid out using the legacy path.
    op.execute(
        "UPDATE clan_bosses SET rewards_processed_at=CASE WHEN spawned_at>0 THEN spawned_at ELSE 1 END "
        "WHERE status='defeated'"
    )


def downgrade() -> None:
    op.drop_column("clan_bosses", "rewards_processed_at")
