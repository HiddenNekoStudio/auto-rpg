"""Receipts and progression storage for seasonal/community features.

Revision ID: 040_progression_and_rewards
Revises: 039_automatic_community_cycles
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "040_progression_and_rewards"
down_revision: str | None = "039_automatic_community_cycles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("community_schedule", sa.Column("last_cleanup_at", sa.BigInteger(), nullable=False, server_default="0"))
    op.create_table(
        "reward_receipts",
        sa.Column("reward_key", sa.String(180), primary_key=True),
        sa.Column("player_uid", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(120), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("idx_reward_receipts_player", "reward_receipts", ["player_uid", "created_at"])
    op.create_table(
        "season_pass_claims",
        sa.Column("season_id", sa.Integer(), primary_key=True),
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("tier", sa.Integer(), primary_key=True),
        sa.Column("claimed_at", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "equipment_presets",
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("slots", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "player_materials",
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("material_id", sa.String(32), primary_key=True),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "clan_achievements",
        sa.Column("clan_id", sa.Integer(), primary_key=True),
        sa.Column("achievement_key", sa.String(40), primary_key=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_clan_achievements_done", "clan_achievements", ["clan_id", "completed_at"])


def downgrade() -> None:
    op.drop_index("idx_clan_achievements_done", table_name="clan_achievements")
    op.drop_table("clan_achievements")
    op.drop_table("player_materials")
    op.drop_table("equipment_presets")
    op.drop_table("season_pass_claims")
    op.drop_index("idx_reward_receipts_player", table_name="reward_receipts")
    op.drop_table("reward_receipts")
    op.drop_column("community_schedule", "last_cleanup_at")
