"""Community features: seasons, clan missions, trades, notifications, events, audit.

Revision ID: 037_community_features
Revises: 036_activity_version
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "037_community_features"
down_revision: str | None = "036_activity_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "game_seasons",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("starts_at", sa.BigInteger(), nullable=False),
        sa.Column("ends_at", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("idx_game_seasons_status", "game_seasons", ["status", "ends_at"])
    op.create_table(
        "season_scores",
        sa.Column("season_id", sa.Integer(), primary_key=True),
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("score", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("kills", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bosses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("xp", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_season_scores_rank", "season_scores", ["season_id", "score"])

    op.create_table(
        "clan_missions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("clan_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("target", sa.Integer(), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reward_gold", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("ends_at", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("completed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_clan_missions_active", "clan_missions", ["clan_id", "status", "ends_at"])
    op.create_table(
        "clan_mission_contributions",
        sa.Column("mission_id", sa.Integer(), primary_key=True),
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("amount", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "trade_offers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("sender_uid", sa.BigInteger(), nullable=False),
        sa.Column("recipient_uid", sa.BigInteger(), nullable=False),
        sa.Column("gem_row_id", sa.Integer(), nullable=False),
        sa.Column("gold_requested", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("completed_at", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("idx_trade_offers_recipient", "trade_offers", ["recipient_uid", "status", "expires_at"])

    op.create_table(
        "player_preferences",
        sa.Column("player_uid", sa.BigInteger(), primary_key=True),
        sa.Column("notifications_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )

    op.create_table(
        "admin_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.BigInteger(), nullable=False),
        sa.Column("ends_at", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("idx_admin_events_active", "admin_events", ["status", "ends_at"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("actor_uid", sa.BigInteger(), nullable=False),
        sa.Column("target_uid", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("details", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("idx_audit_logs_target_time", "audit_logs", ["target_uid", "created_at"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_index("idx_admin_events_active", table_name="admin_events")
    op.drop_table("admin_events")
    op.drop_table("player_preferences")
    op.drop_index("idx_trade_offers_recipient", table_name="trade_offers")
    op.drop_table("trade_offers")
    op.drop_table("clan_mission_contributions")
    op.drop_index("idx_clan_missions_active", table_name="clan_missions")
    op.drop_table("clan_missions")
    op.drop_index("idx_season_scores_rank", table_name="season_scores")
    op.drop_table("season_scores")
    op.drop_index("idx_game_seasons_status", table_name="game_seasons")
    op.drop_table("game_seasons")
