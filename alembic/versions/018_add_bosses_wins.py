"""Add wins column to bosses table

Revision ID: 018_add_bosses_wins
Revises: 017_squash_postgresql
Create Date: 2026-06-02 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '018_add_bosses_wins'
down_revision: str | None = '017_squash_postgresql'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite does not support ``ADD COLUMN IF NOT EXISTS``.  Inspect first so
    # the squash migration and upgrades of existing PostgreSQL databases are
    # both idempotent.
    bind = op.get_bind()
    existing = {column["name"] for column in sa.inspect(bind).get_columns("bosses")}
    if "wins" not in existing:
        op.add_column("bosses", sa.Column("wins", sa.Integer(), server_default=sa.text("0")))


def downgrade() -> None:
    op.drop_column('bosses', 'wins')
