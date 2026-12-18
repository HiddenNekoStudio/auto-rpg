"""Seasonal rankings, shared clan tasks, secure gem trades and admin tools."""
import html
import time

import sqlalchemy as sa
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

import config as cfg
from db import Clan, ClanMember, Player, PlayerGem, database
from services import community_features as community


async def cmd_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = int(time.time())
    season = await database.fetch_one(
        "SELECT id,name,starts_at,ends_at,status FROM game_seasons WHERE status IN ('active','ended') "
        "ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END,id DESC LIMIT 1")
    if not season:
        await update.message.reply_text("Сезон ещё не запускался.")
        return
    rows = await database.fetch_all(
        "SELECT s.player_uid,p.name,s.score,s.kills,s.bosses FROM season_scores s "
        "JOIN users p ON p.uid=s.player_uid WHERE s.season_id=:id "
        "ORDER BY s.score DESC,s.player_uid LIMIT 10", {"id": season["id"]})
    state = "идёт" if season["status"] == "active" and season["ends_at"] > now else "завершён"
    lines = [f"🏆 <b>Сезон: {html.escape(season['name'])}</b>", f"Статус: {state}", "", "<b>Топ-10</b>"]
    lines.extend(f"{i}. {html.escape(r['name'])} — {r['score']} очк. (⚔️ {r['kills']}, 🐉 {r['bosses']})"
                 for i, r in enumerate(rows, 1))
    if not rows:
        lines.append("Пока нет результатов.")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_admin_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    args = context.args
    if args and args[0].lower() == "end":
        _, message = await community.end_season(update.effective_user.id)
        await update.message.reply_text(message)
        return
    try:
        hours, name = int(args[0]), " ".join(args[1:]).strip()
        if not 1 <= hours <= 8760 or not name:
            raise ValueError
    except (ValueError, IndexError):
        await update.message.reply_text("Формат: /admin_season <часы> <название> или /admin_season end")
        return
    now = int(time.time())
    existing = await database.fetch_one(
        "SELECT ends_at FROM game_seasons WHERE status='active' ORDER BY id DESC LIMIT 1")
    if existing and existing["ends_at"] > now:
        await update.message.reply_text("Сначала завершите текущий сезон: /admin_season end")
        return
    if existing:
        await community.end_season(update.effective_user.id)
    row = await database.fetch_one(
        "INSERT INTO game_seasons (name,starts_at,ends_at,status,created_by,created_at) "
        "VALUES (:name,:start,:end,'active',:admin,:now) RETURNING id",
        {"name": name[:80], "start": now, "end": now + hours * 3600,
         "admin": update.effective_user.id, "now": now})
    await community.audit(update.effective_user.id, 0, "season_started", {"id": row["id"], "name": name})
    await community.broadcast(f"🏆 <b>Начался новый сезон: {html.escape(name)}</b> · длительность {hours} ч.")
    await update.message.reply_text(f"Сезон «{name}» запущен на {hours} ч.")


async def cmd_clanmission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    member = await ClanMember.objects.filter(player_uid=update.effective_user.id).get_or_none()
    clan = await Clan.objects.get_or_none(id=member.clan_id) if member else None
    if not clan:
        await update.message.reply_text("Для клановых заданий нужно вступить в клан.")
        return
    row = await database.fetch_one(
        "SELECT kind,target,progress,reward_gold,ends_at,status FROM clan_missions "
        "WHERE clan_id=:id ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END,id DESC LIMIT 1",
        {"id": clan.id})
    if not row:
        await update.message.reply_text("Для клана пока нет заданий.")
        return
    label = {"kill": "победить монстров", "boss": "победить боссов", "xp": "заработать XP"}.get(row["kind"], row["kind"])
    left = max(0, row["ends_at"] - int(time.time()))
    state = "выполнено" if row["status"] == "completed" else "активно" if left else "истекло"
    await update.message.reply_text(
        f"🏰 <b>Задание клана</b> ({state})\n{label}: {row['progress']}/{row['target']}\n"
        f"Награда в банк: {row['reward_gold']} золота · осталось {left // 3600} ч.", parse_mode="HTML")


async def cmd_admin_clanmission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    try:
        kind, target = context.args[0].lower(), int(context.args[1])
        hours = int(context.args[2]) if len(context.args) > 2 else 168
        if kind not in {"kill", "boss", "xp"} or not 1 <= target <= 1_000_000 or not 1 <= hours <= 720:
            raise ValueError
    except (ValueError, IndexError):
        await update.message.reply_text("Формат: /admin_clanmission <kill|boss|xp> <цель> [часы]")
        return
    now, created = int(time.time()), 0
    reward = min(100_000, max(100, target // 10 if kind == "xp" else target * 20))
    for clan in await Clan.objects.all():
        active = await database.fetch_val(
            "SELECT 1 FROM clan_missions WHERE clan_id=:id AND status='active' AND ends_at>:now LIMIT 1",
            {"id": clan.id, "now": now})
        if active:
            continue
        await database.execute(
            "INSERT INTO clan_missions (clan_id,kind,target,progress,reward_gold,status,ends_at,created_by,created_at) "
            "VALUES (:clan,:kind,:target,0,:reward,'active',:ends,:admin,:now)",
            {"clan": clan.id, "kind": kind, "target": target, "reward": reward,
             "ends": now + hours * 3600, "admin": update.effective_user.id, "now": now})
        created += 1
    await community.audit(update.effective_user.id, 0, "clan_missions_created",
                          {"kind": kind, "target": target, "count": created, "reward_gold": reward})
    if created:
        objective = {"kill": "победить монстров", "boss": "победить боссов", "xp": "заработать XP"}[kind]
        await community.broadcast(f"🏰 <b>Новое задание клана:</b> {objective} · цель {target}. Смотрите /clanmission.")
    await update.message.reply_text(f"Задание выдано {created} кланам; награда — {reward} золота в банк.")


async def cmd_trade(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Offer an un-equipped gem for the recipient's gold."""
    try:
        recipient_uid, gem_id, gold = map(int, context.args)
        if recipient_uid == update.effective_user.id or gold < 1:
            raise ValueError
    except (ValueError, TypeError):
        await update.message.reply_text("Формат: /trade <ID игрока> <ID камня> <золото>. Пример: /trade 12345 7 500")
        return
    recipient = await Player.objects.get_or_none(uid=recipient_uid)
    gem = await PlayerGem.objects.filter(id=gem_id, player_uid=update.effective_user.id, equipped=False).get_or_none()
    if not recipient or not gem:
        await update.message.reply_text("Игрок или свободный камень не найден.")
        return
    now = int(time.time())
    offer = await database.fetch_one(
        "INSERT INTO trade_offers (sender_uid,recipient_uid,gem_row_id,gold_requested,status,created_at,expires_at) "
        "VALUES (:sender,:recipient,:gem,:gold,'pending',:now,:expires) RETURNING id",
        {"sender": update.effective_user.id, "recipient": recipient_uid, "gem": gem_id,
         "gold": gold, "now": now, "expires": now + 86400})
    await community.audit(update.effective_user.id, recipient_uid, "trade_offer_created",
                          {"offer_id": offer["id"], "gem_row_id": gem_id, "gold": gold})
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Принять", callback_data=f"trade_accept:{offer['id']}"),
        InlineKeyboardButton("Отклонить", callback_data=f"trade_decline:{offer['id']}"),
    ]])
    await community.notify(recipient_uid,
        f"🤝 Игрок {update.effective_user.id} предлагает камень #{gem_id} за {gold} золота. Срок — 24 часа.", keyboard)
    await update.message.reply_text(f"Предложение #{offer['id']} отправлено игроку {recipient_uid}.")


async def callback_trade(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    action, raw_id = query.data.split(":", 1)
    offer_id = int(raw_id)
    offer = await database.fetch_one("SELECT * FROM trade_offers WHERE id=:id", {"id": offer_id})
    if not offer or offer["recipient_uid"] != query.from_user.id or offer["status"] != "pending":
        await query.edit_message_text("Предложение недоступно.")
        return
    if action == "trade_decline":
        await database.execute("UPDATE trade_offers SET status='declined' WHERE id=:id AND status='pending'",
                               {"id": offer_id})
        await community.audit(query.from_user.id, offer["sender_uid"], "trade_declined", {"offer_id": offer_id})
        await query.edit_message_text("Предложение отклонено.")
        await community.notify(offer["sender_uid"], f"❌ Игрок {query.from_user.id} отклонил обмен #{offer_id}.")
        return
    now = int(time.time())
    try:
        async with database.get_query_executor(transactional=True) as tx:
            locked = await tx.fetch_one(sa.text(
                "SELECT * FROM trade_offers WHERE id=:id AND status='pending' FOR UPDATE").params(id=offer_id))
            if not locked or locked["expires_at"] <= now:
                raise ValueError("Предложение истекло или уже обработано.")
            paid = await tx.fetch_one(sa.text(
                "UPDATE users SET gold=gold-:gold WHERE uid=:uid AND gold>=:gold RETURNING uid"
            ).params(gold=locked["gold_requested"], uid=query.from_user.id))
            if not paid:
                raise ValueError("Недостаточно золота.")
            moved = await tx.fetch_one(sa.text(
                "UPDATE player_gems SET player_uid=:recipient WHERE id=:gem AND player_uid=:sender "
                "AND equipped=FALSE RETURNING id"
            ).params(recipient=query.from_user.id, gem=locked["gem_row_id"], sender=locked["sender_uid"]))
            if not moved:
                raise ValueError("Камень уже недоступен для обмена.")
            await tx.execute(sa.text("UPDATE users SET gold=gold+:gold WHERE uid=:uid").params(
                gold=locked["gold_requested"], uid=locked["sender_uid"]))
            await tx.execute(sa.text("UPDATE trade_offers SET status='completed',completed_at=:now WHERE id=:id").params(
                now=now, id=offer_id))
    except ValueError as exc:
        await query.edit_message_text(str(exc))
        return
    await community.audit(query.from_user.id, offer["sender_uid"], "trade_completed", {
        "offer_id": offer_id, "gem_row_id": offer["gem_row_id"], "gold": offer["gold_requested"]})
    await query.edit_message_text("Обмен завершён.")
    await community.notify(offer["sender_uid"], f"✅ Игрок {query.from_user.id} принял обмен #{offer_id}.")


async def cmd_trades(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = int(time.time())
    rows = await database.fetch_all(
        "SELECT id,sender_uid,gem_row_id,gold_requested,expires_at FROM trade_offers "
        "WHERE recipient_uid=:uid AND status='pending' AND expires_at>:now ORDER BY id DESC LIMIT 10",
        {"uid": update.effective_user.id, "now": now})
    if not rows:
        await update.message.reply_text("Нет ожидающих предложений обмена.")
        return
    for offer in rows:
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("Принять", callback_data=f"trade_accept:{offer['id']}"),
            InlineKeyboardButton("Отклонить", callback_data=f"trade_decline:{offer['id']}"),
        ]])
        await update.message.reply_text(
            f"🤝 Предложение #{offer['id']} от {offer['sender_uid']}: камень #{offer['gem_row_id']} "
            f"за {offer['gold_requested']} золота.", reply_markup=keyboard)


async def cmd_notify(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or context.args[0].lower() not in {"on", "off", "status"}:
        await update.message.reply_text("Использование: /notify on|off|status")
        return
    uid, choice = update.effective_user.id, context.args[0].lower()
    enabled = await community.notifications_enabled(uid) if choice == "status" else choice == "on"
    if choice != "status":
        await database.execute(
            "INSERT INTO player_preferences (player_uid,notifications_enabled,updated_at) "
            "VALUES (:uid,:enabled,:now) ON CONFLICT (player_uid) DO UPDATE "
            "SET notifications_enabled=EXCLUDED.notifications_enabled,updated_at=EXCLUDED.updated_at",
            {"uid": uid, "enabled": enabled, "now": int(time.time())})
        await community.audit(uid, uid, "notification_preference", {"enabled": enabled})
    await update.message.reply_text("Уведомления включены." if enabled else "Уведомления выключены.")


async def cmd_admin_event_create(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    try:
        hours_text, body = update.message.text.partition(" ")[2].split(maxsplit=1)
        hours = int(hours_text)
        title, message = body.split("|", 1)
        title, message = title.strip(), message.strip()
        if not 1 <= hours <= 168 or not title or not message:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Формат: /admin_event_create <часы> <название> | <сообщение>")
        return
    now = int(time.time())
    row = await database.fetch_one(
        "INSERT INTO admin_events (title,message,starts_at,ends_at,status,created_by,created_at) "
        "VALUES (:title,:message,:start,:end,'active',:admin,:now) RETURNING id",
        {"title": title[:120], "message": message[:2000], "start": now,
         "end": now + hours * 3600, "admin": update.effective_user.id, "now": now})
    await community.audit(update.effective_user.id, 0, "event_started", {"id": row["id"], "title": title})
    await community.broadcast(f"📣 <b>{html.escape(title)}</b>\n{html.escape(message)}\nСобытие активно {hours} ч.")
    await update.message.reply_text(f"Событие #{row['id']} запущено.")


async def cmd_admin_event_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    count = await community.stop_events(update.effective_user.id)
    await update.message.reply_text(f"Завершено событий: {count}.")


async def cmd_event(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = int(time.time())
    rows = await database.fetch_all(
        "SELECT title,message,ends_at FROM admin_events WHERE status='active' AND starts_at<=:now AND ends_at>:now "
        "ORDER BY ends_at", {"now": now})
    if not rows:
        await update.message.reply_text("Сейчас временных событий нет.")
        return
    lines = ["📣 <b>Активные события</b>"]
    for row in rows:
        lines.append(f"\n<b>{html.escape(row['title'])}</b>\n{html.escape(row['message'])}\n"
                     f"Осталось: {max(0,row['ends_at']-now)//3600} ч.")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_audit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    try:
        uid = int(context.args[0]) if context.args else 0
        limit = max(1, min(30, int(context.args[1]))) if len(context.args) > 1 else 15
    except ValueError:
        await update.message.reply_text("Формат: /audit [ID игрока] [количество до 30]")
        return
    if uid:
        rows = await database.fetch_all(
            "SELECT actor_uid,target_uid,action,details,created_at FROM audit_logs "
            "WHERE target_uid=:uid ORDER BY id DESC LIMIT :limit", {"uid": uid, "limit": limit})
    else:
        rows = await database.fetch_all(
            "SELECT actor_uid,target_uid,action,details,created_at FROM audit_logs ORDER BY id DESC LIMIT :limit",
            {"limit": limit})
    if not rows:
        await update.message.reply_text("Записей пока нет.")
        return
    lines = ["<b>Журнал действий</b>"]
    for row in rows:
        lines.append(f"\n<code>{row['created_at']}</code> {html.escape(row['action'])} · "
                     f"{row['actor_uid']} → {row['target_uid']}\n"
                     f"<code>{html.escape(str(row['details'] or '')[:180])}</code>")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


def register(app: Application):
    for command, handler in (
        ("season", cmd_season), ("admin_season", cmd_admin_season),
        ("clanmission", cmd_clanmission), ("admin_clanmission", cmd_admin_clanmission),
        ("trade", cmd_trade), ("trades", cmd_trades), ("notify", cmd_notify), ("event", cmd_event),
        ("admin_event_create", cmd_admin_event_create), ("admin_event_stop", cmd_admin_event_stop),
        ("audit", cmd_audit),
    ):
        app.add_handler(CommandHandler(command, handler))
    app.add_handler(CallbackQueryHandler(callback_trade, pattern=r"^trade_(accept|decline):\d+$"))
