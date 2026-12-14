"""services/player_tick.py — Сервис основного игрового тика игрока (PlayerTickService).

Вынесен из loops._process_player_tick, чтобы логику тика держать в одном месте:
- движение (MovementService): блуждание / ход к цели закреплённого квеста;
- локационные квесты при смене координат;
- встречи с боссами (алерты, авто-бой в зоне);
- повышение уровня (ProgressService) + рассылка уведомления;
- начисление XP (раса, VIP, Prestige), HP/MP регенерация, пассивки ON_TICK;
- затухание fight_streak.

Сервис мутирует поля player и возвращает dict с дельтами для атомарного
UPDATE в БД (инкременты, не снапшот).
"""

import json
import time

import config as cfg
from bot import send_to_players
from db import Player
from services.movement_service import MovementService
from services.progress_service import ProgressService


class PlayerTickService:
    """Синглтон-сервис основного игрового тика."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def process(self, bot, player: Player, tick_number: int) -> dict:
        from handlers.quests import get_player_locked_quest
        """Обработка одного игрока за тик.

        Вынесена из main_loop, чтобы ошибка одного игрока
        не роняла весь тик (изоляция + атомарное сохранение дельт).

        Returns:
            dict: данные для атомарного UPDATE в БД (инкременты, не снапшот).
        """

        locked_quest = await get_player_locked_quest(player)
        old_x, old_y = player.x, player.y

        from plugins.vip_shop import get_speed_multiplier
        boost = get_speed_multiplier(player)
        # Движение — единый сервис (блуждание / ход к цели закреплённого квеста).
        MovementService().move(player, locked_quest, boost=boost)

        if old_x != player.x or old_y != player.y:
            from data.locations import find_location
            from handlers.quests import check_location_quests
            from services.quest_service import on_location_enter

            await check_location_quests(bot, player)

            loc = find_location(player.x, player.y)
            if loc and loc.get("quest_enabled", False):
                await on_location_enter(player, loc.get("id"))

            from game.bosses import get_boss_at, resolve_battle, send_boss_encounter_alert
            state_ctx = {}
            try:
                if player.state_context:
                    state_ctx = json.loads(player.state_context) if isinstance(player.state_context, str) else player.state_context
            except (json.JSONDecodeError, TypeError, ValueError):
                state_ctx = {}

            boss, zone_type = await get_boss_at(player.x, player.y)
            if boss and zone_type:
                last_boss_id = state_ctx.get("last_boss_id")
                last_boss_x = state_ctx.get("last_boss_x", 0)
                last_boss_y = state_ctx.get("last_boss_y", 0)
                boss_respawn = getattr(boss, 'respawn_available', 0) or 0
                now_ts = int(time.time())

                distance_from_cached = abs(player.x - last_boss_x) + abs(player.y - last_boss_y)
                should_trigger = (
                    last_boss_id != boss.boss_id or
                    distance_from_cached > cfg.BOSS_MIN_DISTANCE
                )

                if should_trigger:
                    lang = player.lang or "ru"
                    # Герой в активной боевой активности (охота/подземелье/арена) —
                    # авто-бой с боссом не запускаем: запись снапшота боя гонится
                    # бы со тиком активности. Движение и реген при этом работают.
                    in_activity = getattr(player, "activity", "") not in (None, "")
                    alert_sent = False
                    if not in_activity:
                        alert_sent = await send_boss_encounter_alert(bot, player, boss, zone_type, lang)

                        if alert_sent and zone_type == "auto":
                            await resolve_battle(bot, player, boss, forced=True, lang=lang)

                    # reload state_ctx чтобы подхватить кулдауны сохранённые send_boss_encounter_alert / resolve_battle
                    try:
                        state_ctx = json.loads(player.state_context) if isinstance(player.state_context, str) else player.state_context
                    except (json.JSONDecodeError, TypeError, ValueError):
                        pass

                    state_ctx["last_boss_id"] = boss.boss_id
                    state_ctx["last_boss_x"] = boss.x
                    state_ctx["last_boss_y"] = boss.y
                    state_ctx["boss_respawn_at"] = boss_respawn
                    player.state_context = json.dumps(state_ctx)
                    await player.update(_columns=["state_context"])
                elif boss_respawn and boss_respawn > now_ts:
                    pass

            last_boss_id = state_ctx.get("last_boss_id")
            last_boss_x = state_ctx.get("last_boss_x", 0)
            last_boss_y = state_ctx.get("last_boss_y", 0)
            if last_boss_id:
                dist = abs(player.x - last_boss_x) + abs(player.y - last_boss_y)
                if dist > cfg.BOSS_MIN_DISTANCE:
                    state_ctx.pop("last_boss_id", None)
                    state_ctx.pop("last_boss_x", None)
                    state_ctx.pop("last_boss_y", None)
                    state_ctx.pop("boss_respawn_at", None)
                    player.state_context = json.dumps(state_ctx)
                    await player.update(_columns=["state_context"])

        leveled = False
        if player.currentxp >= player.nextxp:
            # Повышение уровня — единый сервис (награда + акты/статы/заклинания).
            text = await ProgressService().levelup(player)
            await send_to_players(bot, text, player_uids=[player.uid])
            leveled = True

        from game.races import get_race_xp_mult
        xp_gain = max(1, int(cfg.INTERVAL * get_race_xp_mult(player.race) + 0.5))
    
        # VIP буст XP
        from plugins.vip_shop import get_xp_multiplier
        xp_mult = get_xp_multiplier(player)
        xp_gain = int(xp_gain * xp_mult)
    
        # Prestige бонус XP
        from plugins.vip_shop import get_prestige_xp_multiplier, has_prestige_xp_bonus
        if has_prestige_xp_bonus(player):
            prestige_mult = get_prestige_xp_multiplier(player)
            xp_gain = int(xp_gain * prestige_mult)
    
        player.currentxp += xp_gain
        player.totalxp += cfg.INTERVAL  # totalxp считает реальное время
    
        # Пассивки ON_TICK (регенерация итд — применяют хилл внутри)
        from game.skills.passives.registry import PassiveSkillRegistry
        await PassiveSkillRegistry.trigger_on_tick(player, tick_number)

        # Базовая регенерация HP/MP (каждый тик) — ПОСЛЕ пассивок:
        # их абсолютная запись hp пишется первой, а наш атомарный дельта-инкремент
        # добавляется поверх без задвоения регена.
        hp_regen = max(1, int(player.max_hp * cfg.HP_REGEN_PCT))
        player.hp = min(player.max_hp, player.hp + hp_regen)
        mp_regen = max(1, int(player.max_mp * cfg.MP_REGEN_PCT))
        player.mp = min(player.max_mp, player.mp + mp_regen)

        # Стамина: уменьшаем fight_streak раз в 5 минут
        decayed = False
        if (tick_number // cfg.INTERVAL) % (cfg.STREAK_DECAY_INTERVAL // cfg.INTERVAL) == 0:
            streak = player.fight_streak or 0
            if streak > 0:
                player.fight_streak = streak - 1
                decayed = True

        return {
            "uid": player.uid,
            "x": player.x,
            "y": player.y,
            "xp_gain": xp_gain,
            "hp_regen": hp_regen,
            "mp_regen": mp_regen,
            "decay": 1 if decayed else 0,
            "levelup": 1 if leveled else 0,
            "level": player.level,
            "currentxp": player.currentxp,
            "nextxp": player.nextxp,
        }
