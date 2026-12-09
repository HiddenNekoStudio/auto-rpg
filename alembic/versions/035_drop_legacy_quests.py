"""Drop legacy global-quest schema (Quest table + PlayerQuest legacy columns)

Revision ID: 035_drop_legacy_quests
Revises: 034_gem_sockets
Create Date: 2026-12-09 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "035_drop_legacy_quests"
down_revision: str | None = "034_gem_sockets"
branch_labels: str | None = None
depends_on: str | None = None

# Legacy-колонки player_quests, оставшиеся после старой глобальной системы квестов.
_LEGACY_COLUMNS = (
    "quest_id",
    "quest_id_str",
    "location_name",
    "location_x",
    "location_y",
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # Таблица глобальных квестов (модель Quest) — больше не используется.
    if insp.has_table("quests"):
        op.drop_table("quests")

    # Legacy-колонки в player_quests.
    if insp.has_table("player_quests"):
        existing = {c["name"] for c in insp.get_columns("player_quests")}
        for col in _LEGACY_COLUMNS:
            if col in existing:
                op.drop_column("player_quests", col)


def downgrade() -> None:
    """Восстановить legacy-колонки и таблицу (best-effort, для реверса)."""
    bind = op.get_bind()
    insp = sa.inspect(bind)

    specs = {
        "quest_id": sa.Column("quest_id", sa.Integer(), server_default=sa.text("0"), nullable=True),
        "quest_id_str": sa.Column("quest_id_str", sa.String(length=50), server_default=sa.text("''"), nullable=True),
        "location_name": sa.Column("location_name", sa.String(length=100), server_default=sa.text("''"), nullable=True),
        "location_x": sa.Column("location_x", sa.Integer(), server_default=sa.text("0"), nullable=True),
        "location_y": sa.Column("location_y", sa.Integer(), server_default=sa.text("0"), nullable=True),
    }

    if insp.has_table("player_quests"):
        existing = {c["name"] for c in insp.get_columns("player_quests")}
        for col, spec in specs.items():
            if col not in existing:
                op.add_column("player_quests", spec)

    if not insp.has_table("quests"):
        op.create_table(
            "quests",
            sa.Column("qid", sa.Integer(), nullable=False),
            sa.Column("players", sa.Text(), nullable=False),
            sa.Column("goal", sa.Text(), nullable=False),
            sa.Column("endxp", sa.Integer(), nullable=False),
            sa.Column("currentxp", sa.Integer(), nullable=False),
            sa.Column("deadline", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("qid"),
        )
