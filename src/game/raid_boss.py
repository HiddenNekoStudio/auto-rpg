"""
game/raid_boss.py — мировой рейд-босс
- спавн одного глобального босса
- авто-вклад урона онлайн-игроками по тику (кулдаун на игрока)
- победа/деспаун, награды вкладчикам
"""
import logging
import time

import config as cfg
from db import Player, RaidBoss, RaidBossHit, database

BOSS_NAMES_RU = ["Разрушитель Миров", "Король Хаоса", "Вечный Мрак", "Пожиратель Звёзд"]
BOSS_NAMES_EN = ["Worldbreaker", "Chaos King", "Eternal Dark", "Star Devourer"]


def boss_name(level: int, lang: str = "ru") -> str:
    names = BOSS_NAMES_RU if lang != "en" else BOSS_NAMES_EN
    return f"{names[(level - 1) % len(names)]} #{level}"


async def spawn() -> RaidBoss | None:
    """Спавн рейд-босса, если его нет. Возвращает босса или None."""
    existing = await RaidBoss.objects.filter(status="active").get_or_none()
    if existing:
        return None
    level = 1
    last = await RaidBoss.objects.order_by("-level").get_or_none()
    if last:
        level = last.level + 1
    hp = cfg.RAID_BOSS_HP_BASE + level * cfg.RAID_BOSS_HP_PER_LEVEL
    now = int(time.time())
    return await RaidBoss.objects.create(
        level=level, name=boss_name(level, "ru"), hp=hp, max_hp=hp,
        spawned_at=now, despawn_at=now + cfg.RAID_BOSS_DURATION, status="active",
    )


async def contribute(boss: RaidBoss, now: int) -> None:
    """Авто-вклад урона онлайн-игроками (кулдаун на игрока)."""
    online = await Player.objects.filter(online=True).all()
    for player in online:
        hit = await RaidBossHit.objects.filter(
            raid_boss_id=boss.id, player_uid=player.uid
        ).get_or_none()
        last = hit.last_hit_at if hit else 0
        if now - last < cfg.RAID_BOSS_HIT_COOLDOWN:
            continue
        damage = max(1, int(player.get_dps() * cfg.RAID_BOSS_DPS_MULT))
        boss.hp = max(0, boss.hp - damage)
        if hit:
            hit.damage += damage
            hit.last_hit_at = now
            await hit.update(_columns=["damage", "last_hit_at"])
        else:
            await RaidBossHit.objects.create(
                raid_boss_id=boss.id, player_uid=player.uid,
                damage=damage, last_hit_at=now,
            )
    await boss.update(_columns=["hp"])


async def award(bot, boss: RaidBoss) -> None:
    """Раздать награды вкладчикам."""
    processed_at = await database.fetch_val(
        "SELECT rewards_processed_at FROM raid_bosses WHERE id=:id", {"id": boss.id})
    if processed_at:
        return
    if boss.status == "active":
        await database.execute("UPDATE raid_bosses SET status='defeated' WHERE id=:id AND status='active'",
                               {"id": boss.id})
        boss.status = "defeated"
    if boss.status != "defeated":
        return
    hits = await RaidBossHit.objects.filter(
        raid_boss_id=boss.id, damage__gt=0
    ).all()
    total = sum(h.damage for h in hits) or 1
    rewarded = []
    from services.economy import credit_player_once
    for h in hits:
        gold = cfg.RAID_BOSS_KILL_GOLD_BASE + int(cfg.RAID_BOSS_KILL_GOLD * h.damage / total)
        try:
            credited = await credit_player_once(
                h.player_uid, {"tokens": cfg.RAID_BOSS_KILL_TOKENS, "gold": gold},
                "raid_boss_reward", f"raid-boss:{boss.id}:{h.player_uid}")
        except ValueError:
            logging.exception("Could not apply raid reward to uid=%s boss=%s", h.player_uid, boss.id)
            continue
        if credited:
            rewarded.append((h.player_uid, gold))

    if rewarded and bot:
        from bot import send_to_players
        try:
            for uid, gold in rewarded:
                p = await Player.objects.get_or_none(uid=uid)
                lang = (p.lang or "ru") if p else "ru"
                if lang == "en":
                    text = (
                        f"👹 <b>Raid boss defeated!</b>\n"
                        f"<b>{boss.name}</b> fell!\n"
                        f"🎁 Reward: +{cfg.RAID_BOSS_KILL_TOKENS}🪙, +{gold}💰"
                    )
                else:
                    text = (
                        f"👹 <b>Рейд-босс побеждён!</b>\n"
                        f"<b>{boss.name}</b> пал!\n"
                        f"🎁 Награда: +{cfg.RAID_BOSS_KILL_TOKENS}🪙, +{gold}💰"
                    )
                await send_to_players(bot, text, player_uids=[uid], parse_mode="HTML")
        except Exception as e:
            logging.error("Raid boss award notify error: %s", e)
    await database.execute("UPDATE raid_bosses SET rewards_processed_at=:now WHERE id=:id AND rewards_processed_at=0",
                           {"now": int(time.time()), "id": boss.id})


async def tick(bot=None) -> int:
    """Игровой тик рейд-босса: спавн, вклад, победа, деспаун."""
    boss = await RaidBoss.objects.filter(status="active").get_or_none()
    now = int(time.time())
    if not boss:
        pending = await database.fetch_one(
            "SELECT id FROM raid_bosses WHERE status='defeated' AND rewards_processed_at=0 ORDER BY id DESC LIMIT 1")
        if pending:
            pending_boss = await RaidBoss.objects.get_or_none(id=pending["id"])
            if pending_boss:
                await award(bot, pending_boss)
            return 0
        last = await RaidBoss.objects.order_by("-id").get_or_none()
        if last and now - last.spawned_at < cfg.RAID_BOSS_SPAWN_INTERVAL:
            return 0
        spawned = await spawn()
        if spawned:
            logging.info("Raid boss spawned: %s lvl %s", spawned.name, spawned.level)
            if bot:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup

                from bot import send_to_players
                keyboard = InlineKeyboardMarkup([[
                    InlineKeyboardButton("⚔️ Открыть /raid", callback_data="raid_menu")
                ]])
                await send_to_players(
                    bot, f"🌍 <b>Появился мировой рейд-босс!</b>\n{spawned.name} · уровень {spawned.level}\n"
                         "Участвуйте в рейде — награды получат все внесшие вклад.",
                    parse_mode="HTML", reply_markup=keyboard)
        return 0
    try:
        if now >= boss.despawn_at:
            boss.status = "despawned"
            await boss.update(_columns=["status"])
            if bot:
                from bot import send_to_players
                await send_to_players(bot, f"⏳ Рейд-босс {boss.name} исчез. Новый рейд появится по расписанию.",
                                      parse_mode="HTML")
            return 1
        await contribute(boss, now)
        if boss.hp <= 0:
            await award(bot, boss)
    except Exception as e:
        logging.error("Raid boss tick error boss=%s: %s", boss.id, e)
    return 1
