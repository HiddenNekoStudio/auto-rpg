"""
services/quest_service.py — Единый сервис квестов (EventBus + вся логика).

Фаза 2: сюда перенесена вся логика из game/quests.py — прогресс событий,
хуки on_* (победы, XP, боссы, смерти, серии, редкий дроп), награды и
штрафы (complete_quest/fail_quest/abandon_quest), кулдауны принятия,
чекеры/очистка (expired/offers/stale completed) и логика слотов.
game/quests.py остался тонким фасадом (__getattr__ → этот модуль).

Тонкие хуки on_monster_defeated / on_xp_gained / on_boss_defeated больше не
начисляют квесты инлайн — они излучают события, а этот сервис подписывается
на PLAYER_MONSTER_DEFEATED / PLAYER_BOSS_DEFEATED / PLAYER_XP_CHANGED и через
общую атомарную логику _process_active_quests двигает прогресс.

Кэш {uid: [active quests]} держит в памяти список активных квестов игрока,
чтобы не ходить в БД на каждое событие: записи синхронизируются in-place
(_process_active_quests обновляет progress/status), а завершённые/просроченные
записи вырезаются из кэша. Обработка по каждому uid сериализуется asyncio.Lock,
а DB остаётся источником истины (все записи — атомарные UPDATE).
"""
import asyncio
import logging
import re
import time

import ormar

import config as cfg
from core.event_bus import (
    EventType,
    GameEvent,
    emit_boss_defeated,
    emit_xp_changed,
    event_bus,
)
from data.quest_config import (
    EVENT_TO_CATEGORY,
    calculate_penalty,
    calculate_rewards,
    is_expired,
)
from db import Player, PlayerQuest, database

logger = logging.getLogger(__name__)


QUEST_THRESHOLDS = [25, 50, 75]
THRESHOLD_ICONS = {
    25: "🔵",
    50: "🟡",
    75: "🟠",
}


def _normalize_monster_type(monster_name: str) -> str:
    """Return the canonical monster id for a displayed or decorated name.

    Legacy encounters pass localized display names while newer systems pass
    ids.  Quests and the bestiary must use ids in both cases; otherwise a
    quest targeting ``goblin`` never advances after a Russian display-name
    encounter.
    """
    if not isinstance(monster_name, str) or not monster_name.strip():
        return ""

    normalized = monster_name.casefold()
    from core.factories import MonsterFactory

    monsters = MonsterFactory.get_config()._data
    for monster in monsters:
        monster_id = monster.get("id", "")
        if normalized == monster_id.casefold():
            return monster_id

    # Match the configured localized species name as a whole word.  This
    # tolerates rank icons, prefixes, and named-elites while avoiding partial
    # matches inside unrelated words.
    for monster in monsters:
        for field in ("name_ru", "name_en"):
            label = str(monster.get(field, "")).casefold().strip()
            if label and re.search(rf"(?<!\w){re.escape(label)}(?!\w)", normalized):
                return monster["id"]
    return ""


async def send_quest_progress_notification(player: Player, quest: PlayerQuest, new_pct: int, bot=None):
    """Отправляет уведомление о прогрессе квеста при пороге 25%/50%/75%"""
    from bot import get_bot
    bot_instance = bot or get_bot()
    if bot_instance is None:
        return
    try:
        from bot import send_to_players
        
        icon = THRESHOLD_ICONS.get(new_pct, "⚪")
        lang = player.lang or "ru"
        
        if lang == "en":
            text = (
                f"{icon} <b>Quest Progress: {quest.title}</b>\n"
                f"Progress: {quest.progress}/{quest.target_count} ({new_pct}%)"
            )
        else:
            text = (
                f"{icon} <b>Прогресс квеста: {quest.title}</b>\n"
                f"Прогресс: {quest.progress}/{quest.target_count} ({new_pct}%)"
            )
        
        await send_to_players(bot_instance, text, player_uids=[player.uid], parse_mode="HTML")
    except Exception as e:
        logging.error(f"Quest progress notification error: {e}")


# ═══════════════════════════════════════════════════════════════
# QUEST PROGRESS CHECKER
# ═══════════════════════════════════════════════════════════════

async def _process_active_quests(
    player: Player,
    active_quests: list,
    event_type: str,
    target_id: str,
    event_data: dict,
):
    """Атомарная обработка списка активных квестов (общая логика прогресса).

    Используется и check_quest_progress, и QuestService. Принимает уже
    отфильтрованный список (или из кэша) — дублирующий запрос не делает.
    """
    now = int(time.time())
    visited_locations: set = set()

    for quest in active_quests:
        # Соответствие цели: точный id, "*" (любой) или пустой.
        if target_id != "*" and quest.target_id not in ("*", ""):
            if quest.target_id != target_id:
                continue

        if quest.category == "explore_any" and target_id != "*":
            if target_id in visited_locations:
                continue
            visited_locations.add(target_id)

        # Дедлайн (0/None = бессрочно).
        if is_expired(quest):
            await fail_quest(player, quest)
            continue

        old_progress = quest.progress

        # Сколько прогресса добавить за это событие.
        if quest.category == "win_battle":
            delta = max(0, event_data.get("count", 1) - old_progress)
        elif quest.category == "earn_xp":
            delta = max(1, event_data.get("amount", 1))
        elif (quest.category == "kill_monster"
                and target_id != "*"
                and quest.target_id not in ("*", "")):
            # Квест на конкретный вид: двойной прогресс.
            delta = cfg.QUEST_TARGET_PROGRESS_MULT
        else:
            delta = 1

        if delta <= 0:
            continue

        # Атомарное увеличение (не больше target_count).
        await database.execute(
            "UPDATE player_quests SET progress = CASE "
            "WHEN progress + :d < :tc THEN progress + :d ELSE :tc END, "
            "last_progress_at = :ts WHERE quest_key = :k AND status = 'active' AND progress < :tc",
            {"d": delta, "tc": quest.target_count, "ts": now, "k": quest.quest_key},
        )

        # Атомарное клейм-завершение: ровно один конкурент выигрывает.
        # RETURNING позволяет надёжно определить число обновлённых строк для
        # всех поддерживаемых async-драйверов, не обращаясь к rowcount.
        row = await database.fetch_one(
            "UPDATE player_quests SET status = 'completed', completed_at = :ts "
            "WHERE quest_key = :k AND status = 'active' AND progress >= :tc "
            "RETURNING quest_key",
            {"ts": now, "k": quest.quest_key, "tc": quest.target_count},
        )
        claimed = row is not None

        # Обновляем локальную копию.
        quest.last_progress_at = now
        if claimed:
            quest.status = "completed"
            quest.completed_at = now
            quest.progress = quest.target_count
            await complete_quest(player, quest)
        else:
            quest.progress = min(old_progress + delta, quest.target_count)

        # Пороги 25/50/75 (только если квест ещё не завершён).
        if not claimed and quest.target_count > 1:
            new_pct = int(quest.progress / quest.target_count * 100)
            old_pct = int(old_progress / quest.target_count * 100)
            for threshold in QUEST_THRESHOLDS:
                if old_pct < threshold <= new_pct:
                    await send_quest_progress_notification(player, quest, threshold)


async def check_quest_progress(
    player: Player,
    event_type: str,
    event_data: dict
):
    """
    Функция проверки прогресса квестов (атомарная).
    Вызывается из game events после побед, получения XP и т.д.

    Args:
        player: Игрок
        event_type: "monster_defeated" | "xp_gained" | "duel_win" | ...
        event_data: {"target_id": <id>, "amount": 100, и т.д.}
    """
    category = EVENT_TO_CATEGORY.get(event_type)
    if not category:
        return

    target_id = event_data.get("target_id", "*")

    quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        category=category,
        status="active"
    ).all()

    await _process_active_quests(player, quests, event_type, target_id, event_data)


async def on_monster_defeated(player: Player, monster_type: str):
    """При победе над монстром (петы + достижения; квесты — через QuestService/события)."""
    from game.pets import add_pet_xp
    try:
        await add_pet_xp(player, cfg.PET_XP_PER_KILL)
    except Exception:
        logging.exception("pet xp on kill error")
    from game.achievements import on_monster_defeated as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on kill error")


async def on_xp_gained(player: Player, amount: int):
    """При получении XP (достижения; квесты — через QuestService/события)."""
    # Квесты: уведомляем сервис событием (одиночный источник для xp).
    await emit_xp_changed(player.uid, amount, "xp")
    from game.achievements import on_xp_gained as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on xp error")


async def on_duel_win(player: Player):
    """При победе в дуэли"""
    await check_quest_progress(
        player,
        "duel_win",
        {"target_id": "player"}
    )
    from game.achievements import on_duel_win as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on duel error")


async def on_location_enter(player: Player, location_id: str):
    """При входе на локацию"""
    await check_quest_progress(
        player,
        "location_enter",
        {"target_id": location_id}
    )


async def on_boss_defeated(player: Player, boss_id: str, team_size: int = 1):
    """При победе над боссом (петы + достижения; квесты — через QuestService/события)."""
    # Квесты: уведомляем сервис событием (одиночный источник для боссов).
    await emit_boss_defeated(player.uid, boss_id, team_size)
    from game.pets import add_pet_xp, maybe_drop_pet
    try:
        await add_pet_xp(player, cfg.PET_XP_PER_BOSS)
        dropped = await maybe_drop_pet(player, "boss")
        if dropped:
            await _notify_pet_drop(player, dropped)
    except Exception:
        logging.exception("pet boss hook error")
    from game.achievements import on_boss_defeated as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on boss error")


# ═══════════════════════════════════════════════════════════════
# НОВЫЕ EVENT TRIGGERS: выживание, серия побед, редкий дроп
# ═══════════════════════════════════════════════════════════════

async def on_death(player: Player):
    """При проигрыше в бою — сброс прогресса квестов серии/выживания."""
    quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        category__in=["survive", "win_battle"],
        status="active"
    ).all()

    for quest in quests:
        if quest.progress > 0:
            quest.progress = 0
            quest.last_progress_at = int(time.time())
            await quest.update()


async def on_win_streak(player: Player, streak_count: int):
    """При победе в бою — обновляет серию побед и квесты выживания"""
    await check_quest_progress(
        player,
        "win_streak",
        {"target_id": "streak", "count": streak_count}
    )
    await check_quest_progress(
        player,
        "battle_won",
        {"target_id": "survive"}
    )
    from game.achievements import on_win_streak as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on streak error")


async def on_rare_drop(player: Player, rarity: str):
    """При получении редкого/легендарного предмета"""
    await check_quest_progress(
        player,
        "rare_drop",
        {"target_id": rarity}
    )
    from game.achievements import on_rare_drop as _ach
    try:
        await _ach(player)
    except Exception:
        logging.exception("achievements on rare drop error")
    from game.pets import maybe_drop_pet
    try:
        dropped = await maybe_drop_pet(player, "rare")
        if dropped:
            await _notify_pet_drop(player, dropped)
    except Exception:
        logging.exception("pet rare drop hook error")


async def _notify_pet_drop(player: Player, pet_id: str):
    """Сообщить игроку о дропнувшемся питомце."""
    try:
        from bot import get_bot, send_to_players
        from game.pets import get_pet_config
        bot = get_bot()
        if bot is None:
            return
        conf = get_pet_config(pet_id) or {}
        lang = player.lang or "ru"
        name = conf.get("name_ru", pet_id) if lang != "en" else conf.get("name_en", pet_id)
        icon = conf.get("icon", "✨")
        if lang == "en":
            text = f"🎁 <b>New pet found!</b>\n{icon} {name} joined you! Check /pets"
        else:
            text = f"🎁 <b>Новый питомец найден!</b>\n{icon} {name} присоединился к тебе! Загляни в /pets"
        await send_to_players(bot, text, player_uids=[player.uid], parse_mode="HTML")
    except Exception as e:
        logging.error(f"Pet drop notification error: {e}")


# ═══════════════════════════════════════════════════════════════
# QUEST COMPLETION
# ═══════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════
# QUEST COOLDOWN (анти-спам /quest_new)
# ═══════════════════════════════════════════════════════════

async def is_quest_on_cooldown(player: Player) -> bool:
    """True, если игрок на кулдауне принятия новых квестов."""
    return (player.quest_cooldown or 0) > int(time.time())


async def apply_quest_cooldown(player: Player, seconds: int = None):
    """Атомарно установить кулдаун принятия новых квестов (не сбрасывать раньше)."""
    if seconds is None:
        seconds = cfg.QUEST_ACCEPT_COOLDOWN
    now = int(time.time())
    await database.execute(
        "UPDATE users SET quest_cooldown = :ts WHERE uid = :uid AND quest_cooldown < :now",
        {"ts": now + seconds, "now": now, "uid": player.uid},
    )


async def complete_quest(player: Player, quest: PlayerQuest, bot=None):
    """Успешное выполнение квеста"""
    
    xp, gold = calculate_rewards(quest.quest_type, player.level)
    # Timed reward events apply to quest rewards as well as hunt/monster payouts.
    from services.community_features import active_multiplier
    xp *= await active_multiplier("xp")
    gold *= await active_multiplier("gold")
    # ponytail: team_bonus для kill_boss удалён — колонки team_size в PlayerQuest нет,
    # getattr возвращал 1, блок был мёртв. Если командные квесты понадобятся — добавить
    # колонку team_size и пересчитать бонус здесь.
    
    # Prestige бонус XP
    from plugins.vip_shop import (
        get_prestige_gold_multiplier,
        get_prestige_xp_multiplier,
        has_prestige_gold_bonus,
        has_prestige_xp_bonus,
    )
    if has_prestige_xp_bonus(player):
        prestige_mult = get_prestige_xp_multiplier(player)
        xp = int(xp * prestige_mult)
    
    # Prestige бонус Gold
    if has_prestige_gold_bonus(player):
        prestige_mult = get_prestige_gold_multiplier(player)
        gold = int(gold * prestige_mult)
    
    tokens = getattr(quest, "bonus_tokens", 0) or 0
    from services.economy import credit_player_once
    credited = await credit_player_once(
        player.uid, {"totalxp": xp, "gold": gold, "tokens": tokens, "totalquests": 1},
        "quest_reward", f"quest:{quest.quest_key or quest.id}")
    if not credited:
        quest.status = "completed"
        quest.completed_at = int(time.time())
        await quest.update()
        return
    player.totalxp += xp
    player.gold += gold
    player.totalquests += 1
    if tokens:
        player.tokens = (player.tokens or 0) + tokens
    
    quest.status = "completed"
    quest.completed_at = int(time.time())
    await quest.update()
    from services.community_features import audit
    await audit(player.uid, player.uid, "quest_reward", {
        "quest_key": quest.quest_key, "xp": xp, "gold": gold, "tokens": tokens
    })
    
    auto_mode = getattr(player, "auto_accept_quests", "off") or "off"
    
    from bot import get_bot
    bot_instance = bot or get_bot()
    if bot_instance is None:
        return
    
    if auto_mode == "silent":
        return
    
    from services.community_features import notify
    
    lang = player.lang or "ru"
    reward_lines = [f"• XP: +{xp}", f"• Gold: +{gold}"]
    if tokens:
        reward_lines.append(f"• 🎫 Tokens: +{tokens}")
    if lang == "en":
        text = f"✅ <b>Quest completed!</b>\n\n<b>{quest.title}</b>\n\n🎁 Reward:\n" + "\n".join(reward_lines)
    else:
        text = f"✅ <b>Квест выполнен!</b>\n\n<b>{quest.title}</b>\n\n🎁 Награда:\n" + "\n".join(reward_lines)
    
    try:
        await notify(player.uid, text)
    except Exception as e:
        logging.error(f"Quest complete notification error: {e}")


# ═══════════════════════════════════════════════════════════════════════
# QUEST FAILURE (TIMEOUT)
# ═══════════════════════════════════════════════════════════════

async def fail_quest(player: Player, quest: PlayerQuest, apply_penalty: bool = True, bot=None):
    """Проваленный квест (истёк дедлайн)"""
    
    if apply_penalty:
        xp_penalty, gold_penalty = calculate_penalty(quest.quest_type)
        
        player.totalxp = max(0, player.totalxp - xp_penalty)
        player.gold = max(0, player.gold - gold_penalty)
        
        await database.execute(
            "UPDATE users SET totalxp = CASE WHEN totalxp - :xp < 0 THEN 0 ELSE totalxp - :xp END, "
            "gold = CASE WHEN gold - :gold < 0 THEN 0 ELSE gold - :gold END WHERE uid = :uid",
            {"xp": xp_penalty, "gold": gold_penalty, "uid": player.uid},
        )
    
    quest.status = "failed"
    await quest.update()
    from services.community_features import audit
    await audit(player.uid, player.uid, "quest_failed", {
        "quest_key": quest.quest_key,
        "xp_penalty": xp_penalty if apply_penalty else 0,
        "gold_penalty": gold_penalty if apply_penalty else 0,
    })
    
    from bot import get_bot
    bot_instance = bot or get_bot()
    if bot_instance is None:
        return
    
    from services.community_features import notify
    lang = player.lang or "ru"
    if lang == "en":
        text = f"❌ <b>Quest failed!</b>\n\n<b>{quest.title}</b>\n\nDeadline expired."
    else:
        text = f"❌ <b>Квест провален!</b>\n\n<b>{quest.title}</b>\n\nИстёк срок выполнения."
    
    try:
        await notify(player.uid, text)
    except Exception as e:
        logging.error(f"Quest fail notification error: {e}")


# ═══════════════════════════════════════════════════════════════
# QUEST ABANDON
# ════════��══════════════════════════════════════════════════════

async def abandon_quest(player: Player, quest: PlayerQuest):
    """Отмена квеста игроком"""
    
    quest.status = "abandoned"
    quest.cooldown_until = int(time.time()) + 600  # 10 минут
    await quest.update()


# ═══════════════════════════════════════════════════════════════════════
# CHECK EXPIRED QUESTS (для loop)
# ═══════════════════════════════════════════════════════════════

async def check_expired_quests():
    """Удаляет истёкшие активные квесты"""
    
    now = int(time.time())

    # 0 (или NULL) = бессрочно — не удаляем.
    expired = await PlayerQuest.objects.filter(
        status="active",
        expires_at__gt=0,
        expires_at__lt=now
    ).all()
    
    count = 0
    for quest in expired:
        await quest.delete()
        count += 1
    
    if count:
        logging.info(f"Deleted {count} expired quests")
    
    return count


# ═══════════════════════════════════════════════════════════════
# ACTIVE QUEST CHECKER
# ═══════════════════════════════════════════════════════════════

async def get_active_quests(player: Player) -> list[PlayerQuest]:
    """Получить активные квесты игрока"""
    return await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    ).all()


async def get_quest_count(player: Player, quest_type: str = None) -> int:
    """Количество активных кquest определённого типа"""
    query = PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    )
    
    if quest_type:
        query = query.filter(quest_type=quest_type)
    
    return await query.count()


async def can_get_quest(player: Player, quest_type: str) -> bool:
    """Проверяет может ли игрок получить новый квест"""
    from data.quest_config import QUEST_TYPE_CONFIG, get_max_slots_for_player, get_slot_cost
    
    config = QUEST_TYPE_CONFIG.get(quest_type)
    if not config:
        return False
    
    now = int(time.time())
    if player.quest_cooldown > now:
        return False
    
    current = await get_quest_count(player, quest_type)
    if current >= config.max_active:
        return False
    
    active_quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    ).all()
    
    used_slots = sum(get_slot_cost(q.quest_type) for q in active_quests)
    max_slots = get_max_slots_for_player(player.level)
    
    return (used_slots + get_slot_cost(quest_type)) <= max_slots


async def get_quest_slots_available(player: Player) -> int:
    """Возвращает количество свободных слотов для квестов"""
    from data.quest_config import get_max_slots_for_player, get_slot_cost
    
    active_quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    ).all()
    
    used_slots = sum(get_slot_cost(q.quest_type) for q in active_quests)
    max_slots = get_max_slots_for_player(player.level)
    
    return max(0, max_slots - used_slots)


# ═══════════════════════════════════════════════════════════════
# QUEST CLEANUP FUNCTIONS
# ═══════════════════════════════════════════════════════════════

async def cleanup_expired_offers():
    """Удаляет предложенные/просроченные/отклонённые квесты старше N минут."""
    import time

    from data.quest_config import OFFERED_EXPIRE_MINUTES
    
    expire_threshold = int(time.time()) - (OFFERED_EXPIRE_MINUTES * 60)
    
    expired_offers = await PlayerQuest.objects.filter(
        status__in=["offered", "expired", "declined"],
        created_at__lt=expire_threshold
    ).all()
    
    count = len(expired_offers)
    for quest in expired_offers:
        await quest.delete()
    
    if count > 0:
        logging.info(f"Cleaned up {count} expired/declined/offered quest offers")
    
    return count


async def cleanup_old_completed_quests(days: int = 7):
    """Удаляет старые выполненные/проваленные/отмененные квесты."""
    from datetime import datetime, timedelta
    
    threshold = int((datetime.now() - timedelta(days=days)).timestamp())
    
    old_quests = await PlayerQuest.objects.filter(
        status__in=["completed", "failed", "abandoned"],
        completed_at__lt=threshold
    ).all()
    
    count = len(old_quests)
    for quest in old_quests:
        await quest.delete()
    
    if count > 0:
        logging.info(f"Cleaned up {count} old completed/failed quests")
    
    return count


async def cleanup_player_quests(player: Player) -> int:
    """Полная очистка всех неактивных квестов игрока."""
    from datetime import datetime, timedelta
    
    threshold = int((datetime.now() - timedelta(days=30)).timestamp())
    
    old_quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status__in=["completed", "failed", "abandoned"],
        completed_at__lt=threshold
    ).all()
    
    count = len(old_quests)
    for quest in old_quests:
        await quest.delete()
    
    return count


async def archive_completed_quest(quest: PlayerQuest) -> bool:
    """Архивирует выполненный квест (для будущего использования)."""
    import time
    
    quest.status = "archived"
    quest.archived_at = int(time.time())
    await quest.update()
    return True


# ═══════════════════════════════════════════════════════════════
# UPDATED QUEST OFFER LOGIC
# ═══════════════════════════════════════════════════════════════

async def can_offer_new_quests(player: Player) -> bool:
    """
    Проверяет может ли игрок получить НОВЫЕ предложения квестов.
    Теперь считает только active квесты (offered не блокируют).
    """
    from data.quest_config import QUEST_COMPLETE_REQUIRED_TO_OFFER, get_max_slots_for_player, get_slot_cost
    
    active_quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    ).all()
    
    used_slots = sum(get_slot_cost(q.quest_type) for q in active_quests)
    max_slots = get_max_slots_for_player(player.level)
    
    if used_slots >= max_slots:
        return False
    
    if used_slots >= max_slots - QUEST_COMPLETE_REQUIRED_TO_OFFER:
        completed_recent = await PlayerQuest.objects.filter(
            player_uid=player.uid,
            status="completed"
        ).order_by("-completed_at").limit(1).all()
        
        if not completed_recent:
            return False
    
    return True


async def get_available_quest_types(player: Player) -> list[str]:
    """Возвращает типы квестов, которые доступны игроку."""
    from data.quest_config import QUEST_TYPE_CONFIG, get_max_slots_for_player, get_slot_cost
    
    active_quests = await PlayerQuest.objects.filter(
        player_uid=player.uid,
        status="active"
    ).all()
    
    used_slots = sum(get_slot_cost(q.quest_type) for q in active_quests)
    max_slots = get_max_slots_for_player(player.level)
    
    available_types = []
    for quest_type, config in QUEST_TYPE_CONFIG.items():
        current_of_type = sum(1 for q in active_quests if q.quest_type == quest_type)
        slot_cost = get_slot_cost(quest_type)
        
        if current_of_type < config.max_active and (used_slots + slot_cost) <= max_slots:
            available_types.append(quest_type)
    
    return available_types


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

            await _process_active_quests(player, quests, event_type, target_id, event_data)

            # Если что-то завершилось/просрочилось — сбросим кэш для свежего reload.
            if any(q.status != "active" for q in quests):
                self._cache[player_uid] = None


# Глобальный экземпляр (создаётся лениво при первом обращении).
QuestService()
