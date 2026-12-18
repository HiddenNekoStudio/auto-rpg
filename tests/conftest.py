"""
Общая тестовая обвязка.

Тесты не должны бить в боевую БД: до первого импорта `config`/`db` подменяем
DBTYPE/DB_PATH на временный SQLite-файл, применяем к нему миграции и держим
соединение открытым на всю сессию.
"""
import asyncio
import os
import tempfile
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command

# ВАЖНО: выставить до импорта config/db — DBSTRING вычисляется на импорте модуля.
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="autorpg-test-"), "test.db")
os.environ["DBTYPE"] = "sqlite+aiosqlite"
os.environ["DB_PATH"] = _TMP_DB
os.environ.setdefault("USE_REDIS", "false")
os.environ.setdefault("PTB_TIMEDELTA", "1")

import db as _db  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _create_schema():
    """Поднять временную SQLite до актуальной схемы через настоящие миграции."""
    project_root = Path(__file__).resolve().parents[1]
    alembic_config = Config(str(project_root / "alembic.ini"))
    command.upgrade(alembic_config, "head")
    yield


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
async def _connected_database():
    """Открыть соединение databases на время теста."""
    if not _db.database.is_connected:
        await _db.database.connect()
    yield
