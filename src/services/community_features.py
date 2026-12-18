"""Persistent community features: seasons, clan missions, trading and audit."""
import asyncio
import html
import json
import logging
import time

import sqlalchemy as sa
from telegram import Bot

from core.event_bus import EventType, GameEvent, event_bus
from db import ClanMember, Player, database

log = logging.getLogger(__name__)
_bot: Bot | None = None
_subscribed = False


async def audit(actor_uid: int, target_uid: int, action: str, details: dict | None = None) -> None:
    try:
        await database.execute(
            "INSERT INTO audit_logs (actor_uid, target_uid, action, details, created_at) "
            "VALUES (:actor, :target, :action, :details, :created)",
            {"actor": actor_uid, "target": target_uid, "action": action,
             "details": json.dumps(details or {}, ensure_ascii=False), "created": int(time.time())},
        )
    except Exception:
        log.exception("Could not persist audit action %s for target %s", action, target_uid)


async def notifications_enabled(uid: int) -> bool:
    row = await database.fetch_one(
        "SELECT notifications_enabled FROM player_preferences WHERE player_uid = :uid", {"uid": uid}
    )
    return bool(row["notifications_enabled"]) if row else True


async def notify(uid: int, text: str, reply_markup=None, parse_mode: str | None = "HTML") -> bool:
    if _bot is None:
        return False
    try:
        if not await notifications_enabled(uid):
            return False
        await _bot.send_message(chat_id=uid, text=text, parse_mode=parse_mode, reply_markup=reply_markup)
        return True
    except Exception as exc:
        log.info("Community notification failed for uid=%s: %s", uid, exc)
        return False


async def _active_season():
    now = int(time.time())
    return await database.fetch_one(
        "SELECT id, name, starts_at, ends_at FROM game_seasons "
        "WHERE status='active' AND starts_at <= :now AND ends_at > :now ORDER BY id DESC LIMIT 1",
        {"now": now},
    )


async def _score_event(event: GameEvent) -> None:
    season = await _active_season()
    if not season:
        return
    uid, data = event.player_uid, event.data
    score = kills = bosses = xp = 0
    if event.event_type == EventType.PLAYER_MONSTER_DEFEATED and not data.get("quest_ping"):
        score, kills = 10, 1
    elif event.event_type == EventType.PLAYER_BOSS_DEFEATED:
        score, bosses = 50, 1
    elif event.event_type == EventType.PLAYER_XP_CHANGED:
        xp = max(0, int(data.get("amount", 0)))
        score = xp // 100
    if not (score or kills or bosses or xp):
        return
    await database.execute(
        "INSERT INTO season_scores (season_id, player_uid, score, kills, bosses, xp) "
        "VALUES (:season, :uid, :score, :kills, :bosses, :xp) "
        "ON CONFLICT (season_id, player_uid) DO UPDATE SET "
        "score=season_scores.score+EXCLUDED.score, kills=season_scores.kills+EXCLUDED.kills, "
        "bosses=season_scores.bosses+EXCLUDED.bosses, xp=season_scores.xp+EXCLUDED.xp",
        {"season": season["id"], "uid": uid, "score": score, "kills": kills, "bosses": bosses, "xp": xp},
    )


async def _advance_clan_mission(event: GameEvent, kind: str, amount: int) -> None:
    if amount <= 0:
        return
    now = int(time.time())
    row = await database.fetch_one(
        "SELECT m.id, m.clan_id, m.target, m.progress, m.reward_gold "
        "FROM clan_missions m JOIN clan_members cm ON cm.clan_id=m.clan_id "
        "WHERE cm.player_uid=:uid AND m.kind=:kind AND m.status='active' AND m.ends_at>:now "
        "ORDER BY m.id LIMIT 1",
        {"uid": event.player_uid, "kind": kind, "now": now},
    )
    if not row:
        return
    completed = False
    async with database.get_query_executor(transactional=True) as tx:
        mission = await tx.fetch_one(sa.text(
            "SELECT id, clan_id, target, progress, reward_gold FROM clan_missions "
            "WHERE id=:id AND status='active' AND ends_at>:now FOR UPDATE"
        ).params(id=row["id"], now=now))
        if not mission:
            return
        delta = min(amount, max(0, mission["target"] - mission["progress"]))
        if delta <= 0:
            return
        new_progress = mission["progress"] + delta
        completed = new_progress >= mission["target"]
        await tx.execute(sa.text(
            "UPDATE clan_missions SET progress=:progress, status=:status, completed_at=:completed "
            "WHERE id=:id"
        ).params(progress=new_progress, status="completed" if completed else "active",
                 completed=now if completed else 0, id=mission["id"]))
        await tx.execute(sa.text(
            "INSERT INTO clan_mission_contributions (mission_id, player_uid, amount) VALUES (:mid,:uid,:amount) "
            "ON CONFLICT (mission_id, player_uid) DO UPDATE "
            "SET amount=clan_mission_contributions.amount+EXCLUDED.amount"
        ).params(mid=mission["id"], uid=event.player_uid, amount=delta))
        if completed:
            await tx.execute(sa.text("UPDATE clans SET bank_gold=bank_gold+:reward WHERE id=:clan").params(
                reward=mission["reward_gold"], clan=mission["clan_id"]))
    await audit(event.player_uid, event.player_uid, "clan_mission_progress",
                {"mission_id": row["id"], "kind": kind, "amount": delta, "completed": completed,
                 "reward_gold": row["reward_gold"] if completed else 0})
    if completed:
        members = await ClanMember.objects.filter(clan_id=row["clan_id"]).all()
        for member in members:
            await notify(member.player_uid,
                         f"🏰 <b>Задание клана выполнено!</b> Банк клана получил {row['reward_gold']} золота.")


async def on_game_event(event: GameEvent) -> None:
    """Update seasonal score, shared missions and the player activity ledger."""
    try:
        await _score_event(event)
        if event.event_type == EventType.PLAYER_MONSTER_DEFEATED and not event.data.get("quest_ping"):
            await _advance_clan_mission(event, "kill", 1)
            await audit(event.player_uid, event.player_uid, "monster_reward", {
                "xp": event.data.get("xp_gained", 0), "gold": event.data.get("gold_gained", 0),
                "monster_id": event.data.get("monster_id", "")})
        elif event.event_type == EventType.PLAYER_BOSS_DEFEATED:
            await _advance_clan_mission(event, "boss", 1)
            await audit(event.player_uid, event.player_uid, "boss_defeated", event.data)
            await notify(event.player_uid, "🐉 <b>Босс побеждён!</b>")
        elif event.event_type == EventType.PLAYER_XP_CHANGED:
            amount = max(0, int(event.data.get("amount", 0)))
            await _advance_clan_mission(event, "xp", amount)
            await audit(event.player_uid, event.player_uid, "xp_reward", {
                "amount": amount, "reason": event.data.get("reason", "")})
        elif event.event_type == EventType.PLAYER_GOLD_CHANGED:
            await audit(event.player_uid, event.player_uid, "gold_change", event.data)
        elif event.event_type == EventType.PLAYER_ITEM_GAINED:
            await audit(event.player_uid, event.player_uid, "item_gained", {
                "slot": event.data.get("slot", ""),
                "item": event.data.get("item", {}),
                "replaced": event.data.get("replaced", False),
            })
    except Exception:
        log.exception("Community event handler failed for %s", event.event_type.value)


async def init(bot: Bot) -> None:
    global _bot, _subscribed
    _bot = bot
    if not _subscribed:
        for event_type in (
            EventType.PLAYER_MONSTER_DEFEATED, EventType.PLAYER_BOSS_DEFEATED,
            EventType.PLAYER_XP_CHANGED, EventType.PLAYER_GOLD_CHANGED, EventType.PLAYER_ITEM_GAINED,
        ):
            event_bus.subscribe(event_type, on_game_event)
        _subscribed = True


async def event_expiry_loop() -> None:
    while True:
        try:
            now = int(time.time())
            expired = await database.fetch_all(
                "SELECT id, title FROM admin_events WHERE status='active' AND ends_at<=:now", {"now": now})
            for event in expired:
                await database.execute("UPDATE admin_events SET status='ended' WHERE id=:id AND status='active'",
                                       {"id": event["id"]})
                await broadcast(f"⏹ <b>Событие завершено:</b> {html.escape(event['title'])}")
                await audit(0, 0, "event_ended", {"event_id": event["id"], "title": event["title"]})
            expired_season = await database.fetch_val(
                "SELECT id FROM game_seasons WHERE status='active' AND ends_at<=:now ORDER BY id DESC LIMIT 1",
                {"now": now},
            )
            if expired_season:
                await end_season(0)
        except Exception:
            log.exception("Community event expiration check failed")
        await asyncio.sleep(60)


async def broadcast(text: str) -> None:
    if _bot is None:
        return
    players = await Player.objects.filter(online=True, optin=True).all()
    for player in players:
        await notify(player.uid, text)


async def stop_events(actor_uid: int) -> int:
    rows = await database.fetch_all("SELECT id,title FROM admin_events WHERE status='active'")
    await database.execute("UPDATE admin_events SET status='ended' WHERE status='active'")
    for row in rows:
        await audit(actor_uid, 0, "event_stopped", {"id": row["id"], "title": row["title"]})
    if rows:
        await broadcast("⏹ <b>Текущие временные события завершены администратором.</b>")
    return len(rows)


async def end_season(actor_uid: int) -> tuple[bool, str]:
    season = await database.fetch_one(
        "SELECT id,name FROM game_seasons WHERE status='active' ORDER BY id DESC LIMIT 1")
    if not season:
        return False, "Активный сезон не найден."
    async with database.get_query_executor(transactional=True) as tx:
        closed = await tx.fetch_one(sa.text(
            "UPDATE game_seasons SET status='ended' WHERE id=:id AND status='active' RETURNING id"
        ).params(id=season["id"]))
        if not closed:
            return False, "Сезон уже завершён."
        winners = await tx.fetch_all(sa.text(
            "SELECT player_uid, score FROM season_scores WHERE season_id=:id ORDER BY score DESC, player_uid LIMIT 3"
        ).params(id=season["id"]))
        rewards = (30, 20, 10)
        for rank, winner in enumerate(winners):
            reward = rewards[rank]
            await tx.execute(sa.text("UPDATE users SET tokens=tokens+:reward WHERE uid=:uid").params(
                reward=reward, uid=winner["player_uid"]))
    winner_records = [
        {"rank": rank + 1, "player_uid": winner["player_uid"], "score": winner["score"],
         "tokens": rewards[rank]}
        for rank, winner in enumerate(winners)
    ]
    await audit(actor_uid, 0, "season_ended", {"season_id": season["id"], "winners": winner_records})
    await broadcast(f"🏁 <b>Сезон «{html.escape(season['name'])}» завершён!</b> "
                    "Награды за места 1–3: 30, 20 и 10 токенов.")
    return True, f"Сезон «{season['name']}» завершён; награждено игроков: {len(winners)}."
