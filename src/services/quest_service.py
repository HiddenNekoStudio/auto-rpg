"""
services/quest_service.py — Единый обработчик прогресса квестов (EventBus).

Тонкие хуки on_monster_defeated / on_xp_gained / on_boss_defeated больше не
начисляют квесты инлайн — они излучают события, а этот сервис подписывается
на PLAYER_MONSTER_DEFEATED / PLAYER_BOSS_DEFEATED / PLAYER_XP_CHANGED и через
общую атомарную логику game.quests._process_active_quests двигает прогресс.

Кэш {uid: [active quests]} держит в памяти список активных квестов игрока,
чтобы не ходить в БД на каждое событие: записи синхронизируются in-place
(_process_active_quests обновляет progress/status), а завершённые/просроченные
записи вырезаются из кэша. Обработка по каждому uid сериализуется asyncio.Lock,
а DB остаётся источником истины (все записи — атомарные UPDATE).
"""
import asyncio
import logging

import ormar

from core.event_bus import EventType, GameEvent, event_bus
from data.quest_config import EVENT_TO_CATEGORY
from db import Player, PlayerQuest

logger = logging.getLogger(__name__)


class QuestService:
    """Singleton-сервис прогресса квестов. Собирает события EventBus."""

    _instance = None
    _subscribed = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._cache = {}
            cls._instance._locks = {}
            cls._instance._subscribe()
        return cls._instance

    # ── Подписка на события ────────────────────────────────────────
    def _subscribe(self):
        if self._subscribed:
            return
        event_bus.subscribe(EventType.PLAYER_MONSTER_DEFEATED, self._on_monster_defeated)
        event_bus.subscribe(EventType.PLAYER_BOSS_DEFEATED, self._on_boss_defeated)
        event_bus.subscribe(EventType.PLAYER_XP_CHANGED, self._on_xp_gained)
        self._subscribed = True

    # ── Публичный API (инвалидация кэша при изменении состояния) ────
    def invalidate(self, player_uid: int) -> None:
        """Сбросить кэш активных квестов игрока (загрузится заново при событии)."""
        self._cache.pop(player_uid, None)

    # ── Обработчики событий ────────────────────────────────────────
    async def _on_monster_defeated(self, event: GameEvent) -> None:
        data = event.data
        monster_id = data.get("monster_id", "") or "*"
        await self._handle(event.player_uid, "monster_defeated", monster_id, {"target_id": monster_id})

    async def _on_boss_defeated(self, event: GameEvent) -> None:
        data = event.data
        boss_id = data.get("boss_id", "") or "*"
        await self._handle(event.player_uid, "boss_defeated", boss_id, {"target_id": boss_id})

    async def _on_xp_gained(self, event: GameEvent) -> None:
        data = event.data
        amount = data.get("amount", 1)
        # earn_xp: цель "*" (любая XP), delta = max(1, amount).
        await self._handle(event.player_uid, "xp_gained", "*", {"target_id": "*", "amount": amount})

    # ── Внутренняя обработка ───────────────────────────────────────
    def _lock(self, uid: int) -> asyncio.Lock:
        lock = self._locks.get(uid)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[uid] = lock
        return lock

    async def _get_active_quests(self, uid: int) -> list:
        """Вернуть список активных квестов игрока (из кэша или свежий запрос)."""
        cached = self._cache.get(uid)
        if cached is None:
            quests = await PlayerQuest.objects.filter(
                player_uid=uid, status="active"
            ).all()
            self._cache[uid] = quests
            return quests
        # Вырежем записи, ушедшие из статуса active мимо нас.
        live = [q for q in cached if q.status == "active"]
        self._cache[uid] = live
        return live

    async def _handle(self, player_uid: int, event_type: str, target_id: str, event_data: dict) -> None:
        category = EVENT_TO_CATEGORY.get(event_type)
        if not category:
            return

        lock = self._lock(player_uid)
        async with lock:
            try:
                player = await Player.objects.get(uid=player_uid)
            except ormar.NoMatch:
                return  # игрока нет — пропускаем событие
            except Exception:
                logger.exception("Quest event ignored after player lookup failed: uid=%s", player_uid)
                return

            all_active = await self._get_active_quests(player_uid)
            quests = [q for q in all_active if q.category == category]
            if not quests:
                # Кэш не пустой, но по категории нет — оставляем как есть.
                return

            from game.quests import _process_active_quests
            await _process_active_quests(player, quests, event_type, target_id, event_data)

            # Если что-то завершилось/просрочилось — сбросим кэш для свежего reload.
            if any(q.status != "active" for q in quests):
                self._cache[player_uid] = None


# Глобальный экземпляр (создаётся лениво при первом обращении).
QuestService()
