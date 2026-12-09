"""
tests/test_quest_service.py — QuestService (event_bus) на квест-прогрессе.

Покрыто:
1. Кэш {uid: [active quests]}: ленивое загрузка + переиспользование через события без повторного запроса, invalidate().
2. Маршрутизация события → сервиса + фильтр по category (earn_xp не трогается монстрами и наоборот).
3. Атомарное клейм-завершение через события: ровно одно completion, progress капает в target_count.

Используем реальную SQLite (conftest) для атомарных UPDATE/claim, но патчим
complete_quest/fail_quest/notification, чтобы не зависеть от наград/бота.
"""
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

NOW = int(time.time()) + 3600


async def _real_player(uid: int):
    """Создать реальную запись игрока во временной БД."""
    from db import Player
    p = Player(uid=uid, name=f"p{uid}")
    await p.save()
    return p


async def _real_quest(player_uid: int, category: str, target_id: str, target_count: int, key: str):
    """Создать реальную активную запись квеста во временной БД."""
    from db import PlayerQuest
    q = PlayerQuest(
        player_uid=player_uid,
        quest_type="test",
        category=category,
        title="T",
        description="D",
        target_id=target_id,
        target_count=target_count,
        progress=0,
        status="active",
        expires_at=NOW + 10_000_000,
        quest_key=key,
    )
    await q.save()
    return q


@pytest.fixture(autouse=True)
def _clear_cache():
    """Обнуляем кэш singleton'а перед каждым тестом (изоляция)."""
    from services.quest_service import QuestService
    svc = QuestService()
    svc._cache.clear()
    yield
    svc._cache.clear()


# ────────────────────────────────────────────────
# 1. Кэш: ленивое загрузка + переиспользование + invalidate
# ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cache_reuse_and_invalidate():
    from services.quest_service import QuestService
    svc = QuestService()
    uid = 7001
    sentinel = [MagicMock()]
    svc._cache[uid] = sentinel

    # Переиспользование: БД не трогаем, возвращаем тот же список.
    got = await svc._get_active_quests(uid)
    assert got is sentinel

    # invalidate: кэш сброшен.
    svc.invalidate(uid)
    assert uid not in svc._cache


@pytest.mark.asyncio
async def test_cache_load_once_across_events():
    """filter() вызывается ровно один раз на ДВЕ монстр-события одного uid."""
    from services.quest_service import QuestService

    await _real_player(7002)
    q = await _real_quest(7002, "kill_monster", "*", 5, "k-c1")

    from db import PlayerQuest as PQ
    real = [q]

    with patch("db.PlayerQuest.objects.filter") as mock_filter:
        fake_manager = MagicMock()
        fake_manager.all = AsyncMock(return_value=real)
        mock_filter.return_value = fake_manager

        svc.invalidate(7002)  # старт с пустого кэша

        from core.event_bus import emit_monster_defeated
        await emit_monster_defeated(7002, 0, 0, 1, "*", quest_ping=True)
        await emit_monster_defeated(7002, 0, 0, 1, "*", quest_ping=True)

        # Оба обработчика должны были читать квесты из памяти: запрос в БД — один.
        assert mock_filter.call_count == 1


# ────────────────────────────────────────────────
# 2. Маршрутизация + фильтр по category
# ────────────────────────────────────────────────

@pytest.mark.asyncio
@patch("game.quests.complete_quest", new_callable=AsyncMock)
@patch("game.quests.fail_quest", new_callable=AsyncMock)
@patch("game.quests.send_quest_progress_notification", new_callable=AsyncMock)
async def test_category_isolation(mock_notify, mock_fail, mock_complete):
    from services.quest_service import QuestService

    uid = 7010
    await _real_player(uid)
    kill_q = await _real_quest(uid, "kill_monster", "*", 5, "k-kill")
    xp_q = await _real_quest(uid, "earn_xp", "xp", 10, "k-xp")

    from db import PlayerQuest

    # Монстр → только kill_monster прогрессится, earn_xp нет.
    from core.event_bus import emit_monster_defeated
    await emit_monster_defeated(uid, 0, 0, 1, "*", quest_ping=True)

    k = await PlayerQuest.objects.get_or_none(quest_key="k-kill")
    x = await PlayerQuest.objects.get_or_none(quest_key="k-xp")
    assert k.progress == 1
    assert x.progress == 0  # earn_xp не тронулся монстром

    # XP → только earn_xp (delta = amount), kill_monster нет.
    from core.event_bus import emit_xp_changed
    await emit_xp_changed(uid, 40, "xp")

    k2 = await PlayerQuest.objects.get_or_none(quest_key="k-kill")
    x2 = await PlayerQuest.objects.get_or_none(quest_key="k-xp")
    assert k2.progress == 1  # kill не тронулся XP
    assert x2.progress == 40  # earn_xp капает amount


# ────────────────────────────────────────────────
# 3. Атомарное клейм-завершение через события
# ────────────────────────────────────────────────

@pytest.mark.asyncio
@patch("game.quests.complete_quest", new_callable=AsyncMock)
@patch("game.quests.fail_quest", new_callable=AsyncMock)
@patch("game.quests.send_quest_progress_notification", new_callable=AsyncMock)
async def test_atomic_claim_and_cap(mock_notify, mock_fail, mock_complete):
    from services.quest_service import QuestService

    uid = 7020
    await _real_player(uid)
    q = await _real_quest(uid, "kill_monster", "*", 2, "k-cap")

    from core.event_bus import emit_monster_defeated
    # Событие 1: progress 0 -> 1 (не completion).
    await emit_monster_defeated(uid, 0, 0, 1, "*", quest_ping=True)
    assert mock_complete.await_count == 0

    # Событие 2: progress 1 -> 2 = target_count -> ровно один completion.
    await emit_monster_defeated(uid, 0, 0, 1, "*", quest_ping=True)
    from db import PlayerQuest
    after = await PlayerQuest.objects.get_or_none(quest_key="k-cap")
    assert after.status == "completed"
    assert after.progress == 2
    assert mock_complete.await_count == 1

    # Событие 3: квест уже завершён (и вырезан из кэша) — no-op, completion не дублируется.
    await emit_monster_defeated(uid, 0, 0, 1, "*", quest_ping=True)
    assert mock_complete.await_count == 1
