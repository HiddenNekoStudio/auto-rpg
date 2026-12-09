"""Add exclusive activity + optimistic version columns

Revision ID: 036_activity_version
Revises: 035_drop_legacy_quests
Create Date: 2026-12-09 10:00:00.000000

users.activity — одна активная боевая активность ("" / hunt / dungeon / arena),
   закрывает гонку снапшотов hunting/dungeon/arena циклов.
users.version, dungeon_runs.version, arena_runs.version — оптимистичные
   версии для read-modify-write записей боевого состояния.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "036_activity_version"
down_revision: str | None = "035_drop_legacy_quests"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column('users', sa.Column(
        'activity', sa.String(length=20), server_default=sa.text("''"), nullable=False))
    op.add_column('users', sa.Column(
        'version', sa.Integer(), server_default=sa.text('0'), nullable=False))
    op.add_column('dungeon_runs', sa.Column(
        'version', sa.Integer(), server_default=sa.text('0'), nullable=False))
    op.add_column('arena_runs', sa.Column(
        'version', sa.Integer(), server_default=sa.text('0'), nullable=False))


def downgrade() -> None:
    op.drop_column('arena_runs', 'version')
    op.drop_column('dungeon_runs', 'version')
    op.drop_column('users', 'version')
    op.drop_column('users', 'activity')
