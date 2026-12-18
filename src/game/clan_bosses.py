"""
game/clan_bosses.py — клановые боссы
- спавн кланам без активного босса (по уровню клана)
- авто-вклад урона онлайн-членами по тику (кулдаун на игрока)
- победа/деспаун, награды вкладчикам и клан-XP
"""
import logging
import time

import sqlalchemy as sa

import config as cfg
from db import Clan, ClanBoss, ClanBossHit, ClanMember, Player, database

BOSS_NAMES_RU = ["Теневой Титан", "Ледяной Колосс", "Пожиратель Душ", "Гниющий Король", "Бездна"]
BOSS_NAMES_EN = ["Shadow Titan", "Frozen Colossus", "Soul Devourer", "Rotting King", "Abyss"]


def _boss_name(level: int, lang: str = "ru") -> str:
    names = BOSS_NAMES_RU if lang != "en" else BOSS_NAMES_EN
    return f"{names[(level - 1) % len(names)]} #{level}"


def _clan_xp_to_next(level: int) -> int:
    return 200 + (level - 1) * 300


async def spawn_for_clans() -> int:
    """Спавн боссов кланам без активного. Возвращает число созданных."""
    clans = await Clan.objects.filter(level__gte=cfg.CLAN_BOSS_MIN_CLAN_LEVEL).all()
    spawned = 0
    now = int(time.time())
    for clan in clans:
        existing = await ClanBoss.objects.filter(
            clan_id=clan.id, status="active"
        ).get_or_none()
        if existing:
            continue
        hp = cfg.CLAN_BOSS_HP_BASE + clan.level * cfg.CLAN_BOSS_HP_PER_LEVEL
        await ClanBoss.objects.create(
            clan_id=clan.id, level=clan.level, name=_boss_name(clan.level, "ru"),
            hp=hp, max_hp=hp, spawned_at=now,
            despawn_at=now + cfg.CLAN_BOSS_DURATION, status="active",
        )
        spawned += 1
    if spawned:
        logging.info("Spawned %d clan bosses", spawned)
    return spawned


async def _contribute(boss: ClanBoss, now: int) -> None:
    """Авто-вклад урона онлайн-членами клана (кулдаун на игрока)."""
    members = await ClanMember.objects.filter(clan_id=boss.clan_id).all()
    for m in members:
        player = await Player.objects.get_or_none(uid=m.player_uid)
        if not player or not player.online:
            continue
        hit = await ClanBossHit.objects.filter(
            clan_boss_id=boss.id, player_uid=player.uid
        ).get_or_none()
        last = hit.last_hit_at if hit else 0
        if now - last < cfg.CLAN_BOSS_HIT_COOLDOWN:
            continue
        damage = max(1, int(player.get_dps() * cfg.CLAN_BOSS_DPS_MULT))
        boss.hp = max(0, boss.hp - damage)
        if hit:
            hit.damage += damage
            hit.last_hit_at = now
            await hit.update(_columns=["damage", "last_hit_at"])
        else:
            await ClanBossHit.objects.create(
                clan_boss_id=boss.id, player_uid=player.uid,
                damage=damage, last_hit_at=now,
            )
    await boss.update(_columns=["hp"])


async def _award(bot, boss: ClanBoss) -> None:
    """Раздать награды вкладчикам и XP клану."""
    now = int(time.time())
    rewards: list[tuple[int, int]] = []
    from services.economy import change_balances
    async with database.get_query_executor(transactional=True) as tx:
        # Claim the boss in the same transaction as payouts. Concurrent ticks
        # lose this conditional update; errors roll the claim back for retry.
        claimed = await tx.fetch_one(sa.text(
            "UPDATE clan_bosses SET status='defeated',rewards_processed_at=:now "
            "WHERE id=:id AND status='active' AND rewards_processed_at=0 RETURNING id"
        ).params(now=now, id=boss.id))
        if not claimed:
            return

        hits = await tx.fetch_all(sa.text(
            "SELECT player_uid,damage FROM clan_boss_hits WHERE clan_boss_id=:boss_id AND damage>0"
        ).params(boss_id=boss.id))
        total = sum(int(hit["damage"]) for hit in hits) or 1
        for hit in hits:
            uid = int(hit["player_uid"])
            exists = await tx.fetch_one(sa.text("SELECT uid FROM users WHERE uid=:uid").params(uid=uid))
            if not exists:
                continue
            gold = cfg.CLAN_BOSS_KILL_GOLD_BASE + int(cfg.CLAN_BOSS_KILL_GOLD * int(hit["damage"]) / total)
            await change_balances(tx, uid, {"tokens": cfg.CLAN_BOSS_KILL_TOKENS, "gold": gold})
            rewards.append((uid, gold))

        clan_row = await tx.fetch_one(sa.text(
            "UPDATE clans SET xp=xp+:xp WHERE id=:clan_id RETURNING xp,level"
        ).params(xp=cfg.CLAN_BOSS_CLAN_XP, clan_id=boss.clan_id))
        if clan_row:
            clan_xp = int(clan_row["xp"])
            clan_level = int(clan_row["level"])
            while clan_xp >= _clan_xp_to_next(clan_level):
                clan_xp -= _clan_xp_to_next(clan_level)
                clan_level += 1
            await tx.execute(sa.text(
                "UPDATE clans SET xp=:xp,level=:level WHERE id=:clan_id"
            ).params(xp=clan_xp, level=clan_level, clan_id=boss.clan_id))

    boss.status = "defeated"
    boss.rewards_processed_at = now
    if rewards and bot:
        from bot import send_to_players
        for uid, gold in rewards:
            try:
                player = await Player.objects.get_or_none(uid=uid)
                lang = (player.lang or "ru") if player else "ru"
                if lang == "en":
                    message = (
                        f"👹 <b>Clan boss defeated!</b>\n<b>{boss.name}</b> fell!\n"
                        f"🎁 Reward: +{cfg.CLAN_BOSS_KILL_TOKENS}🪙, +{gold}💰"
                    )
                else:
                    message = (
                        f"👹 <b>Клановый босс побеждён!</b>\n<b>{boss.name}</b> пал!\n"
                        f"🎁 Награда: +{cfg.CLAN_BOSS_KILL_TOKENS}🪙, +{gold}💰"
                    )
                await send_to_players(bot, message, player_uids=[uid], parse_mode="HTML")
            except Exception as e:
                logging.error("Clan boss award notify error uid=%s: %s", uid, e)


async def tick(bot=None) -> int:
    """Игровой тик клановых боссов: деспаун, вклад, победа."""
    bosses = await ClanBoss.objects.filter(status="active").all()
    if not bosses:
        return 0
    now = int(time.time())
    for boss in bosses:
        try:
            if now >= boss.despawn_at:
                boss.status = "despawned"
                await boss.update(_columns=["status"])
                continue
            await _contribute(boss, now)
            if boss.hp <= 0:
                await _award(bot, boss)
        except Exception as e:
            logging.error("Clan boss tick error boss=%s: %s", boss.id, e)
    return len(bosses)
