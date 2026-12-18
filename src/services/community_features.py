"""Persistent community features: seasons, clan missions, trading and audit."""
import asyncio
import html
import json
import logging
import random
import time

import sqlalchemy as sa
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from core.event_bus import EventType, GameEvent, event_bus
from db import ClanMember, database

log = logging.getLogger(__name__)
_bot: Bot | None = None
_subscribed = False
_multipliers: tuple[float, dict[str, int]] = (0.0, {"xp": 1, "gold": 1})
_expiry_failures = 0
AUTO_SEASON_HOURS = 24 * 7
AUTO_EVENT_INTERVAL = 24 * 3600
AUTO_EVENT_HOURS = 6
PARTICIPATION_TOKENS = 5
SEASON_THEMES = ("Пылающий рубеж", "Ледяная корона", "Зов дракона", "Тени древних", "Золотой рассвет")
AUTO_EVENTS = (
    ("Час охотника", "Время удвоенной добычи опыта!", "xp"),
    ("Золотой поток", "За победы над врагами выдаётся вдвое больше золота!", "gold"),
    ("Испытание героев", "Опыт удваивается на время события!", "xp"),
)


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
    from services.notifications import notifications_enabled as get_enabled
    return await get_enabled(uid)


async def notify(uid: int, text: str, reply_markup=None, parse_mode: str | None = "HTML") -> bool:
    if _bot is None:
        return False
    try:
        from services.notifications import send_to_player
        return bool(await send_to_player(_bot, uid, text, parse_mode=parse_mode or "HTML",
                                         reply_markup=reply_markup))
    except Exception as exc:
        log.info("Community notification failed for uid=%s: %s", uid, exc)
        return False


def activity_markup(destination: str) -> InlineKeyboardMarkup:
    """One-tap navigation buttons for event and season announcements."""
    labels = {
        "season": ("🏆 Открыть /season", "season_open"),
        "event": ("📣 Открыть /event", "event_open"),
        "clanmission": ("🏰 Открыть /clanmission", "clanmission_open"),
    }
    label, callback_data = labels[destination]
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=callback_data)]])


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
        await _score_clan_event(event)
        await _advance_weekly_contract(event)
        if event.event_type == EventType.PLAYER_MONSTER_DEFEATED and not event.data.get("quest_ping"):
            event_bonus = int(await active_multiplier("xp") > 1 or await active_multiplier("gold") > 1)
            await _grant_material(event.player_uid, 1 + event_bonus)
            await _advance_clan_mission(event, "kill", 1)
            await _advance_clan_achievement(event.player_uid, "kill_100", 1, 100, 10000)
            await audit(event.player_uid, event.player_uid, "monster_reward", {
                "xp": event.data.get("xp_gained", 0), "gold": event.data.get("gold_gained", 0),
                "monster_id": event.data.get("monster_id", "")})
        elif event.event_type == EventType.PLAYER_BOSS_DEFEATED:
            event_bonus = int(await active_multiplier("xp") > 1 or await active_multiplier("gold") > 1)
            await _grant_material(event.player_uid, 5 + 2 * event_bonus)
            await _advance_clan_mission(event, "boss", 1)
            await _advance_clan_achievement(event.player_uid, "boss_10", 1, 10, 25000)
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


async def _grant_material(uid: int, amount: int) -> None:
    await database.execute(
        "INSERT INTO player_materials (player_uid,material_id,quantity) VALUES (:uid,'arcane_shard',:amount) "
        "ON CONFLICT (player_uid,material_id) DO UPDATE "
        "SET quantity=player_materials.quantity+EXCLUDED.quantity",
        {"uid": uid, "amount": amount})


async def _advance_clan_achievement(uid: int, key: str, amount: int, target: int, reward_gold: int) -> None:
    clan_id = await database.fetch_val("SELECT clan_id FROM clan_members WHERE player_uid=:uid", {"uid": uid})
    if not clan_id:
        return
    completed_now = False
    async with database.get_query_executor(transactional=True) as tx:
        await tx.execute(sa.text(
            "INSERT INTO clan_achievements (clan_id,achievement_key,progress,completed_at) "
            "VALUES (:clan,:key,0,0) ON CONFLICT DO NOTHING"
        ).params(clan=clan_id, key=key))
        row = await tx.fetch_one(sa.text(
            "SELECT progress,completed_at FROM clan_achievements WHERE clan_id=:clan "
            "AND achievement_key=:key FOR UPDATE"
        ).params(clan=clan_id, key=key))
        if row["completed_at"]:
            return
        progress = min(target, row["progress"] + amount)
        completed_now = progress >= target
        await tx.execute(sa.text(
            "UPDATE clan_achievements SET progress=:progress,completed_at=:completed "
            "WHERE clan_id=:clan AND achievement_key=:key"
        ).params(progress=progress, completed=int(time.time()) if completed_now else 0,
                 clan=clan_id, key=key))
        if completed_now:
            await tx.execute(sa.text("UPDATE clans SET bank_gold=bank_gold+:gold WHERE id=:clan").params(
                gold=reward_gold, clan=clan_id))
    if completed_now:
        label = "100 побед над монстрами" if key == "kill_100" else "10 побед над боссами"
        await audit(uid, 0, "clan_achievement_completed", {"clan_id": clan_id, "achievement": key,
                                                              "reward_gold": reward_gold})
        members = await ClanMember.objects.filter(clan_id=clan_id).all()
        for member in members:
            await notify(member.player_uid,
                         f"🏅 <b>Достижение клана выполнено:</b> {label}. В банк добавлено {reward_gold} золота.")


async def active_multiplier(effect: str) -> int:
    """Return the strongest active reward multiplier for an event effect."""
    global _multipliers
    cached_at, cached = _multipliers
    if time.monotonic() - cached_at >= 5:
        now = int(time.time())
        row = await database.fetch_one(
            "SELECT MAX(CASE WHEN effect='xp' THEN multiplier END) AS xp, "
            "MAX(CASE WHEN effect='gold' THEN multiplier END) AS gold FROM admin_events "
            "WHERE status='active' AND starts_at<=:now AND ends_at>:now", {"now": now})
        cached = {key: max(1, min(5, int(row[key] or 1))) for key in ("xp", "gold")}
        _multipliers = (time.monotonic(), cached)
    return cached.get(effect, 1)


def _week_start(now: int | None = None) -> int:
    import datetime
    current = datetime.datetime.fromtimestamp(now or time.time(), datetime.timezone.utc)
    monday = current.date() - datetime.timedelta(days=current.weekday())
    return int(datetime.datetime.combine(monday, datetime.time.min, datetime.timezone.utc).timestamp())


async def _advance_weekly_contract(event: GameEvent) -> None:
    kind, amount = None, 0
    if event.event_type == EventType.PLAYER_MONSTER_DEFEATED and not event.data.get("quest_ping"):
        kind, amount = "kill", 1
    elif event.event_type == EventType.PLAYER_BOSS_DEFEATED:
        kind, amount = "boss", 1
    elif event.event_type == EventType.PLAYER_XP_CHANGED:
        kind, amount = "xp", max(0, int(event.data.get("amount", 0)))
    if not kind or amount <= 0:
        return
    uid, week = event.player_uid, _week_start()
    config = {"kill": (20, 250, 2), "boss": (3, 500, 3), "xp": (5000, 400, 2)}[kind]
    await database.execute(
        "INSERT INTO weekly_contracts (player_uid,week_start,kind,target,progress,reward_gold,reward_tokens) "
        "VALUES (:uid,:week,:kind,:target,0,:gold,:tokens) ON CONFLICT DO NOTHING",
        {"uid": uid, "week": week, "kind": kind, "target": config[0], "gold": config[1], "tokens": config[2]})
    async with database.get_query_executor(transactional=True) as tx:
        row = await tx.fetch_one(sa.text(
            "SELECT target,progress,claimed,reward_gold,reward_tokens FROM weekly_contracts "
            "WHERE player_uid=:uid AND week_start=:week AND kind=:kind FOR UPDATE"
        ).params(uid=uid, week=week, kind=kind))
        if not row or row["claimed"] or row["progress"] >= row["target"]:
            return
        progress = min(row["target"], row["progress"] + amount)
        completed = progress >= row["target"]
        await tx.execute(sa.text(
            "UPDATE weekly_contracts SET progress=:progress,completed_at=:completed "
            "WHERE player_uid=:uid AND week_start=:week AND kind=:kind"
        ).params(progress=progress, completed=int(time.time()) if completed else 0,
                 uid=uid, week=week, kind=kind))
        if completed:
            for reward_kind, reward_amount in (("gold", row["reward_gold"]), ("tokens", row["reward_tokens"])):
                await tx.execute(sa.text(
                    "INSERT INTO reward_inbox (player_uid,kind,amount,reason,created_at) "
                    "VALUES (:uid,:kind,:amount,:reason,:now)"
                ).params(uid=uid, kind=reward_kind, amount=reward_amount,
                         reason=f"Контракт недели: {kind}", now=int(time.time())))
    if completed:
        await audit(uid, uid, "weekly_contract_completed", {"kind": kind, "week": week})
        await notify(uid, f"📜 <b>Контракт выполнен!</b> Награда отправлена в /inbox.")


async def _score_clan_event(event: GameEvent) -> None:
    if event.event_type == EventType.PLAYER_MONSTER_DEFEATED:
        if event.data.get("quest_ping"):
            return
        score, kills, bosses = 10, 1, 0
    elif event.event_type == EventType.PLAYER_BOSS_DEFEATED:
        score, kills, bosses = 50, 0, 1
    else:
        return
    clan_id = await database.fetch_val("SELECT clan_id FROM clan_members WHERE player_uid=:uid", {"uid": event.player_uid})
    season = await _active_season()
    if not clan_id or not season:
        return
    await database.execute(
        "INSERT INTO clan_season_scores (season_id,clan_id,score,kills,bosses) VALUES (:season,:clan,:score,:kills,:bosses) "
        "ON CONFLICT (season_id,clan_id) DO UPDATE SET score=clan_season_scores.score+EXCLUDED.score, "
        "kills=clan_season_scores.kills+EXCLUDED.kills,bosses=clan_season_scores.bosses+EXCLUDED.bosses",
        {"season": season["id"], "clan": clan_id, "score": score, "kills": kills, "bosses": bosses})


async def queue_reward(uid: int, kind: str, amount: int, reason: str) -> None:
    if kind not in {"gold", "tokens"} or amount <= 0:
        raise ValueError("Unsupported reward")
    await database.execute(
        "INSERT INTO reward_inbox (player_uid,kind,amount,reason,created_at) VALUES (:uid,:kind,:amount,:reason,:now)",
        {"uid": uid, "kind": kind, "amount": amount, "reason": reason[:160], "now": int(time.time())})


async def claim_inbox_item(uid: int, item_id: int) -> bool:
    async with database.get_query_executor(transactional=True) as tx:
        row = await tx.fetch_one(sa.text(
            "SELECT id,kind,amount FROM reward_inbox WHERE id=:id AND player_uid=:uid AND status='pending' FOR UPDATE"
        ).params(id=item_id, uid=uid))
        if not row:
            return False
        column = {"gold": "gold", "tokens": "tokens"}.get(row["kind"])
        if not column or row["amount"] <= 0:
            raise ValueError("Invalid inbox reward")
        from services.economy import change_balances
        await change_balances(tx, uid, {column: row["amount"]})
        await tx.execute(sa.text(
            "UPDATE reward_inbox SET status='claimed',claimed_at=:now WHERE id=:id AND status='pending'"
        ).params(now=int(time.time()), id=item_id))
    await audit(uid, uid, "inbox_reward_claimed", {"item_id": item_id, "kind": row["kind"], "amount": row["amount"]})
    return True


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
    global _expiry_failures
    while True:
        try:
            now = int(time.time())
            expired = await database.fetch_all(
                "SELECT id, title FROM admin_events WHERE status='active' AND ends_at<=:now", {"now": now})
            for event in expired:
                await database.execute("UPDATE admin_events SET status='ended' WHERE id=:id AND status='active'",
                                       {"id": event["id"]})
                await broadcast(f"⏹ <b>Событие завершено:</b> {html.escape(event['title'])}",
                                reply_markup=activity_markup("event"))
                await audit(0, 0, "event_ended", {"event_id": event["id"], "title": event["title"]})
            expired_season = await database.fetch_val(
                "SELECT id FROM game_seasons WHERE status='active' AND ends_at<=:now ORDER BY id DESC LIMIT 1",
                {"now": now},
            )
            if expired_season:
                await end_season(0)
            await ensure_active_season()
            await generate_scheduled_event()
            await cleanup_old_records()
            if _expiry_failures >= 3:
                await _alert_admins("✅ Фоновое обслуживание снова работает.")
            _expiry_failures = 0
        except Exception as exc:
            _expiry_failures += 1
            log.exception("Community event expiration check failed")
            if _expiry_failures == 3:
                await _alert_admins(f"⚠️ Фоновое обслуживание сообщества падает 3 цикла подряд: {type(exc).__name__}.")
        await asyncio.sleep(60)


async def _alert_admins(message: str) -> None:
    if _bot is None:
        return
    import config as cfg
    for uid in cfg.SERVER_ADMINS:
        try:
            await _bot.send_message(chat_id=uid, text=message)
        except Exception:
            log.exception("Could not send background-task alert to admin %s", uid)


async def cleanup_old_records() -> int:
    """Run low-risk retention cleanup once per day; preserve season history."""
    now = int(time.time())
    cutoff_30d, cutoff_180d, cutoff_365d = now - 30 * 86400, now - 180 * 86400, now - 365 * 86400
    async with database.get_query_executor(transactional=True) as tx:
        await tx.fetch_one(sa.text("SELECT id FROM community_schedule WHERE id=1 FOR UPDATE"))
        last_cleanup = await tx.fetch_val(sa.text("SELECT last_cleanup_at FROM community_schedule WHERE id=1"))
        if int(last_cleanup or 0) + 86400 > now:
            return 0
        await tx.execute(sa.text("UPDATE community_schedule SET last_cleanup_at=:now WHERE id=1").params(now=now))
        await tx.execute(sa.text(
            "UPDATE trade_offers SET status='expired' WHERE status='pending' AND expires_at<=:now"
        ).params(now=now))
        await tx.execute(sa.text(
            "DELETE FROM trade_offers WHERE status IN ('completed','declined','expired') AND created_at<:cutoff"
        ).params(cutoff=cutoff_30d))
        await tx.execute(sa.text(
            "UPDATE market_listings SET status='expired' WHERE status='active' AND expires_at<=:now"
        ).params(now=now))
        await tx.execute(sa.text(
            "DELETE FROM market_listings WHERE status<>'active' AND created_at<:cutoff"
        ).params(cutoff=cutoff_180d))
        await tx.execute(sa.text("DELETE FROM admin_events WHERE status<>'active' AND created_at<:cutoff").params(
            cutoff=cutoff_180d))
        await tx.execute(sa.text("DELETE FROM audit_logs WHERE created_at<:cutoff").params(cutoff=cutoff_365d))
        await tx.execute(sa.text(
            "DELETE FROM reward_inbox WHERE status='claimed' AND claimed_at<:cutoff"
        ).params(cutoff=cutoff_180d))
        await tx.execute(sa.text("DELETE FROM weekly_contracts WHERE week_start<:cutoff").params(
            cutoff=cutoff_180d))
        await tx.execute(sa.text("DELETE FROM reward_receipts WHERE created_at<:cutoff").params(
            cutoff=cutoff_365d))
    return 1


async def start_season(name: str, duration_hours: int, actor_uid: int) -> dict:
    """Start a named season under the shared scheduler lock."""
    now = int(time.time())
    async with database.get_query_executor(transactional=True) as tx:
        await tx.fetch_one(sa.text("SELECT id FROM community_schedule WHERE id=1 FOR UPDATE"))
        current = await tx.fetch_one(sa.text(
            "SELECT id FROM game_seasons WHERE status='active' ORDER BY id DESC LIMIT 1 FOR UPDATE"))
        if current:
            raise ValueError("Сейчас уже идёт сезон. Завершите его через /admin_season end.")
        row = await tx.fetch_one(sa.text(
            "INSERT INTO game_seasons (name,starts_at,ends_at,status,created_by,created_at) "
            "VALUES (:name,:start,:end,'active',:admin,:now) RETURNING id"
        ).params(name=name[:80], start=now, end=now + duration_hours * 3600,
                 admin=actor_uid, now=now))
    await audit(actor_uid, 0, "season_started", {"id": row["id"], "name": name, "automatic": actor_uid == 0})
    await broadcast(f"🏆 <b>Начался новый сезон: {html.escape(name)}</b> · длительность {duration_hours} ч.",
                    reply_markup=activity_markup("season"))
    return {"id": row["id"], "name": name, "starts_at": now, "ends_at": now + duration_hours * 3600}


async def ensure_active_season() -> dict | None:
    """Create the next seven-day season if no season is active."""
    now = int(time.time())
    created = None
    async with database.get_query_executor(transactional=True) as tx:
        await tx.fetch_one(sa.text("SELECT id FROM community_schedule WHERE id=1 FOR UPDATE"))
        current = await tx.fetch_one(sa.text(
            "SELECT id FROM game_seasons WHERE status='active' ORDER BY id DESC LIMIT 1 FOR UPDATE"))
        if current:
            return None
        number = int(await tx.fetch_val(sa.text("SELECT COALESCE(MAX(id),0)+1 FROM game_seasons")))
        name = f"Сезон {number}: {random.choice(SEASON_THEMES)}"
        row = await tx.fetch_one(sa.text(
            "INSERT INTO game_seasons (name,starts_at,ends_at,status,created_by,created_at) "
            "VALUES (:name,:start,:end,'active',0,:now) RETURNING id"
        ).params(name=name, start=now, end=now + AUTO_SEASON_HOURS * 3600, now=now))
        created = {"id": row["id"], "name": name}
    if created:
        await audit(0, 0, "season_started", {**created, "automatic": True})
        await broadcast(f"🏆 <b>Автоматически начался сезон: {html.escape(created['name'])}</b> · 7 дней.",
                        reply_markup=activity_markup("season"))
    return created


async def generate_scheduled_event() -> dict | None:
    """Generate one six-hour XP/gold event at most once per 24 hours."""
    now = int(time.time())
    created = None
    async with database.get_query_executor(transactional=True) as tx:
        await tx.fetch_one(sa.text("SELECT id FROM community_schedule WHERE id=1 FOR UPDATE"))
        active = await tx.fetch_one(sa.text(
            "SELECT id FROM admin_events WHERE status='active' AND starts_at<=:now AND ends_at>:now LIMIT 1"
        ).params(now=now))
        last_at = await tx.fetch_val(sa.text(
            "SELECT last_auto_event_at FROM community_schedule WHERE id=1"))
        if active or int(last_at or 0) + AUTO_EVENT_INTERVAL > now:
            return None
        title, message, effect = random.choice(AUTO_EVENTS)
        row = await tx.fetch_one(sa.text(
            "INSERT INTO admin_events (title,message,starts_at,ends_at,status,created_by,created_at,effect,multiplier) "
            "VALUES (:title,:message,:start,:end,'active',0,:now,:effect,2) RETURNING id"
        ).params(title=title, message=message, start=now, end=now + AUTO_EVENT_HOURS * 3600,
                 now=now, effect=effect))
        await tx.execute(sa.text("UPDATE community_schedule SET last_auto_event_at=:now WHERE id=1").params(now=now))
        created = {"id": row["id"], "title": title, "message": message, "effect": effect}
    if created:
        await audit(0, 0, "event_started", {**created, "automatic": True})
        await broadcast(f"✨ <b>Автоматическое событие: {html.escape(created['title'])}</b>\n"
                        f"{html.escape(created['message'])}\n×2 · 6 часов.",
                        reply_markup=activity_markup("event"))
    return created


async def broadcast(text: str, reply_markup=None) -> None:
    if _bot is None:
        return
    from bot import send_to_players
    await send_to_players(_bot, text, parse_mode="HTML", reply_markup=reply_markup)


async def stop_events(actor_uid: int) -> int:
    rows = await database.fetch_all("SELECT id,title FROM admin_events WHERE status='active'")
    await database.execute("UPDATE admin_events SET status='ended' WHERE status='active'")
    if rows:
        await database.execute(
            "UPDATE community_schedule SET last_auto_event_at=:now WHERE id=1", {"now": int(time.time())})
    for row in rows:
        await audit(actor_uid, 0, "event_stopped", {"id": row["id"], "title": row["title"]})
    if rows:
        await broadcast("⏹ <b>Текущие временные события завершены администратором.</b>",
                        reply_markup=activity_markup("event"))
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
        participants = await tx.fetch_all(sa.text(
            "SELECT player_uid FROM season_scores WHERE season_id=:id AND score>0 ORDER BY player_uid"
        ).params(id=season["id"]))
        rewards = (30, 20, 10)
        from services.economy import change_balances
        if participants:
            await tx.execute(sa.text(
                "UPDATE users SET tokens=tokens+:reward WHERE uid IN "
                "(SELECT player_uid FROM season_scores WHERE season_id=:season AND score>0)"
            ).params(reward=PARTICIPATION_TOKENS, season=season["id"]))
        for rank, winner in enumerate(winners):
            reward = rewards[rank]
            await change_balances(tx, winner["player_uid"], {"tokens": reward})
        clan_winners = await tx.fetch_all(sa.text(
            "SELECT clan_id,score FROM clan_season_scores WHERE season_id=:id "
            "ORDER BY score DESC,clan_id LIMIT 3"
        ).params(id=season["id"]))
        clan_rewards = (30000, 20000, 10000)
        for rank, winner in enumerate(clan_winners):
            await tx.execute(sa.text("UPDATE clans SET bank_gold=bank_gold+:reward WHERE id=:id").params(
                reward=clan_rewards[rank], id=winner["clan_id"]))
    winner_records = [
        {"rank": rank + 1, "player_uid": winner["player_uid"], "score": winner["score"],
         "tokens": rewards[rank]}
        for rank, winner in enumerate(winners)
    ]
    await audit(actor_uid, 0, "season_ended", {
        "season_id": season["id"], "participants": len(participants),
        "participation_tokens": PARTICIPATION_TOKENS, "winners": winner_records})
    await audit(actor_uid, 0, "clan_season_ended", {"season_id": season["id"], "winners": [
        {"rank": rank + 1, "clan_id": winner["clan_id"], "score": winner["score"], "gold": clan_rewards[rank]}
        for rank, winner in enumerate(clan_winners)]})
    await broadcast(f"🏁 <b>Сезон «{html.escape(season['name'])}» завершён!</b> "
                    f"Все участники получили {PARTICIPATION_TOKENS} токенов; топ-3 получили призы 30, 20 и 10 токенов.",
                    reply_markup=activity_markup("season"))
    return True, f"Сезон «{season['name']}» завершён; участников награждено: {len(participants)}."
