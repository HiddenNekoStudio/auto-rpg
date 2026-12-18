"""Weekly contracts, clan seasons, reward inbox, market and event modifiers.

Revision ID: 038_gameplay_expansion
Revises: 037_community_features
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "038_gameplay_expansion"
down_revision: str | None = "037_community_features"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("admin_events", sa.Column("effect", sa.String(16), nullable=False, server_default="message"))
    op.add_column("admin_events", sa.Column("multiplier", sa.Integer(), nullable=False, server_default="1"))
    op.create_table(
        "clan_season_scores",
        sa.Column("season_id", sa.Integer(), primary_key=True),
        sa.Column("clan_id", sa.Integer(), primary_key=True),
        sa.Column("score", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("kills", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bosses", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("idx_clan_season_rank", "clan_season_scores", ["season_id", "score"])
    op.create_table(
        "weekly_contracts",
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("week_start", sa.BigInteger(), primary_key=True),
        sa.Column("kind", sa.String(12), primary_key=True),
        sa.Column("target", sa.Integer(), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reward_gold", sa.Integer(), nullable=False),
        sa.Column("reward_tokens", sa.Integer(), nullable=False),
        sa.Column("claimed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("completed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_weekly_contracts_user", "weekly_contracts", ["player_uid", "week_start"])
    op.create_table(
        "reward_inbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("player_uid", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(160), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("claimed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_reward_inbox_pending", "reward_inbox", ["player_uid", "status", "id"])
    op.create_table(
        "market_listings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("seller_uid", sa.BigInteger(), nullable=False),
        sa.Column("gem_row_id", sa.Integer(), nullable=False),
        sa.Column("price_gold", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="active"),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("buyer_uid", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_market_listings_active", "market_listings", ["status", "expires_at"])
    op.create_index(
        "uq_market_listing_active_gem", "market_listings", ["gem_row_id"], unique=True,
        postgresql_where=sa.text("status = 'active'"), sqlite_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index("uq_market_listing_active_gem", table_name="market_listings")
    op.drop_index("idx_market_listings_active", table_name="market_listings")
    op.drop_table("market_listings")
    op.drop_index("idx_reward_inbox_pending", table_name="reward_inbox")
    op.drop_table("reward_inbox")
    op.drop_index("idx_weekly_contracts_user", table_name="weekly_contracts")
    op.drop_table("weekly_contracts")
    op.drop_index("idx_clan_season_rank", table_name="clan_season_scores")
    op.drop_table("clan_season_scores")
    op.drop_column("admin_events", "multiplier")
    op.drop_column("admin_events", "effect")
