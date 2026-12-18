"""Seasonal rankings, shared clan tasks, secure gem trades and admin tools."""
import html
import time

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

import config as cfg
from core.telegram_utils import safe_edit
from db import Clan, ClanMember, Player, PlayerGem, database
from services import community_features as community


async def build_season_text() -> str:
    now = int(time.time())
    season = await database.fetch_one(
        "SELECT id,name,starts_at,ends_at,status FROM game_seasons WHERE status IN ('active','ended') "
        "ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END,id DESC LIMIT 1")
    if not season:
        return "Сезон ещё не запускался."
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
    return "\n".join(lines)


async def cmd_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(await build_season_text(), parse_mode="HTML")


async def callback_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await safe_edit(query, await build_season_text(), parse_mode="HTML")


async def cmd_admin_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    args = context.args
    if args and args[0].lower() == "end":
        ended, message = await community.end_season(update.effective_user.id)
        if ended:
            next_season = await community.ensure_active_season()
            if next_season:
                message += f" Автоматически запущен следующий сезон: «{next_season['name']}» (7 дней)."
        await update.message.reply_text(message)
        return
    try:
        hours, name = int(args[0]), " ".join(args[1:]).strip()
        if not 1 <= hours <= 8760 or not name:
            raise ValueError
    except (ValueError, IndexError):
        await update.message.reply_text("Формат: /admin_season <часы> <название> или /admin_season end")
        return
    try:
        await community.start_season(name, hours, update.effective_user.id)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return
    await update.message.reply_text(f"Сезон «{name}» запущен на {hours} ч.")


async def build_clanmission_text(uid: int) -> str:
    member = await ClanMember.objects.filter(player_uid=uid).get_or_none()
    clan = await Clan.objects.get_or_none(id=member.clan_id) if member else None
    if not clan:
        return "Для клановых заданий нужно вступить в клан."
    row = await database.fetch_one(
        "SELECT kind,target,progress,reward_gold,ends_at,status FROM clan_missions "
        "WHERE clan_id=:id ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END,id DESC LIMIT 1",
        {"id": clan.id})
    if not row:
        return "Для клана пока нет заданий."
    label = {"kill": "победить монстров", "boss": "победить боссов", "xp": "заработать XP"}.get(row["kind"], row["kind"])
    left = max(0, row["ends_at"] - int(time.time()))
    state = "выполнено" if row["status"] == "completed" else "активно" if left else "истекло"
    return (f"🏰 <b>Задание клана</b> ({state})\n{label}: {row['progress']}/{row['target']}\n"
            f"Награда в банк: {row['reward_gold']} золота · осталось {left // 3600} ч.")


async def cmd_clanmission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(await build_clanmission_text(update.effective_user.id), parse_mode="HTML")


async def callback_clanmission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await safe_edit(query, await build_clanmission_text(query.from_user.id), parse_mode="HTML")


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
        await community.broadcast(
            f"🏰 <b>Новое задание клана:</b> {objective} · цель {target}. Смотрите /clanmission.",
            reply_markup=community.activity_markup("clanmission"))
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
    listed = await database.fetch_val("SELECT 1 FROM market_listings WHERE gem_row_id=:id AND status='active'", {"id": gem_id})
    if listed:
        await update.message.reply_text("Этот камень выставлен на рынок.")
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
            from services.economy import change_balances
            try:
                await change_balances(tx, query.from_user.id, {"gold": -locked["gold_requested"]})
            except ValueError:
                raise ValueError("Недостаточно золота.") from None
            moved = await tx.fetch_one(sa.text(
                "UPDATE player_gems SET player_uid=:recipient WHERE id=:gem AND player_uid=:sender "
                "AND equipped=FALSE AND NOT EXISTS (SELECT 1 FROM market_listings ml "
                "WHERE ml.gem_row_id=player_gems.id AND ml.status='active' AND ml.expires_at>:now) RETURNING id"
            ).params(recipient=query.from_user.id, gem=locked["gem_row_id"], sender=locked["sender_uid"], now=now))
            if not moved:
                raise ValueError("Камень уже недоступен для обмена.")
            await change_balances(tx, locked["sender_uid"], {"gold": locked["gold_requested"]})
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
        effect = "message"
        if body.split(maxsplit=1)[0].lower() in {"xp", "gold", "message"}:
            effect, body = body.split(maxsplit=1)
            effect = effect.lower()
        title, message = body.split("|", 1)
        title, message = title.strip(), message.strip()
        if not 1 <= hours <= 168 or not title or not message:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Формат: /admin_event_create <часы> [xp|gold|message] <название> | <сообщение>")
        return
    now = int(time.time())
    row = await database.fetch_one(
        "INSERT INTO admin_events (title,message,starts_at,ends_at,status,created_by,created_at,effect,multiplier) "
        "VALUES (:title,:message,:start,:end,'active',:admin,:now,:effect,:multiplier) RETURNING id",
        {"title": title[:120], "message": message[:2000], "start": now,
         "end": now + hours * 3600, "admin": update.effective_user.id, "now": now,
         "effect": effect, "multiplier": 2 if effect in {"xp", "gold"} else 1})
    await community.audit(update.effective_user.id, 0, "event_started", {"id": row["id"], "title": title})
    effect_text = f" · бонус ×2 {effect}" if effect in {"xp", "gold"} else ""
    await community.broadcast(
        f"📣 <b>{html.escape(title)}</b>\n{html.escape(message)}{effect_text}\nСобытие активно {hours} ч.",
        reply_markup=community.activity_markup("event"))
    await update.message.reply_text(f"Событие #{row['id']} запущено.")


async def cmd_admin_event_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in cfg.SERVER_ADMINS:
        return
    count = await community.stop_events(update.effective_user.id)
    await update.message.reply_text(f"Завершено событий: {count}.")


async def build_event_text() -> str:
    now = int(time.time())
    rows = await database.fetch_all(
        "SELECT title,message,ends_at,effect,multiplier FROM admin_events WHERE status='active' AND starts_at<=:now AND ends_at>:now "
        "ORDER BY ends_at", {"now": now})
    if not rows:
        return "Сейчас временных событий нет."
    lines = ["📣 <b>Активные события</b>"]
    for row in rows:
        effect = "" if row["effect"] == "message" else f"\nБонус: ×{row['multiplier']} {html.escape(row['effect'])}"
        lines.append(f"\n<b>{html.escape(row['title'])}</b>\n{html.escape(row['message'])}{effect}\n"
                     f"Осталось: {max(0,row['ends_at']-now)//3600} ч.")
    return "\n".join(lines)


async def cmd_event(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(await build_event_text(), parse_mode="HTML")


async def callback_event(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await safe_edit(query, await build_event_text(), parse_mode="HTML")


async def cmd_contracts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services.community_features import _week_start
    uid, week = update.effective_user.id, _week_start()
    defaults = (("kill", 20, 250, 2), ("boss", 3, 500, 3), ("xp", 5000, 400, 2))
    for kind, target, gold, tokens in defaults:
        await database.execute(
            "INSERT INTO weekly_contracts (player_uid,week_start,kind,target,reward_gold,reward_tokens) "
            "VALUES (:uid,:week,:kind,:target,:gold,:tokens) ON CONFLICT DO NOTHING",
            {"uid": uid, "week": week, "kind": kind, "target": target, "gold": gold, "tokens": tokens})
    rows = await database.fetch_all(
        "SELECT kind,target,progress,reward_gold,reward_tokens FROM weekly_contracts "
        "WHERE player_uid=:uid AND week_start=:week ORDER BY kind", {"uid": uid, "week": week})
    names = {"kill": "Победы над монстрами", "boss": "Победы над боссами", "xp": "Заработать XP"}
    lines = ["📜 <b>Контракты недели</b>"]
    lines.extend(f"{names[row['kind']]}: {row['progress']}/{row['target']} — "
                 f"{row['reward_gold']} золота + {row['reward_tokens']} токена" for row in rows)
    lines.append("Завершённые награды можно забрать командой /inbox.")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_inbox(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if context.args:
        try:
            item_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Использование: /inbox [ID награды]")
            return
        claimed = await community.claim_inbox_item(uid, item_id)
        await update.message.reply_text("Награда получена." if claimed else "Награда уже получена или недоступна.")
        return
    rows = await database.fetch_all(
        "SELECT id,kind,amount,reason FROM reward_inbox WHERE player_uid=:uid AND status='pending' ORDER BY id LIMIT 20",
        {"uid": uid})
    if not rows:
        await update.message.reply_text("В почте пока нет наград.")
        return
    names = {"gold": "золота", "tokens": "токенов"}
    await update.message.reply_text("📬 <b>Награды в почте</b>\n" + "\n".join(
        f"#{r['id']} · {r['amount']} {names.get(r['kind'],r['kind'])} · {html.escape(r['reason'])}" for r in rows)
        + "\nЗабрать: /inbox <ID>", parse_mode="HTML")


async def cmd_market(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await database.execute(
        "UPDATE market_listings SET status='expired' WHERE status='active' AND expires_at<=:now",
        {"now": int(time.time())})
    if context.args and context.args[0].lower() == "cancel":
        try:
            listing_id = int(context.args[1])
        except (ValueError, IndexError):
            await update.message.reply_text("Формат: /market cancel <ID лота>")
            return
        row = await database.fetch_one(
            "UPDATE market_listings SET status='cancelled' WHERE id=:id AND seller_uid=:uid "
            "AND status='active' RETURNING id,gem_row_id",
            {"id": listing_id, "uid": uid})
        if not row:
            await update.message.reply_text("Активный лот не найден.")
            return
        await community.audit(uid, 0, "market_listing_cancelled", {"listing_id": row["id"], "gem_id": row["gem_row_id"]})
        await update.message.reply_text(f"Лот #{row['id']} снят; камень снова доступен в инвентаре.")
        return
    if context.args and context.args[0].lower() == "history":
        rows = await database.fetch_all(
            "SELECT id,gem_row_id,price_gold,status,created_at FROM market_listings "
            "WHERE seller_uid=:uid OR buyer_uid=:uid ORDER BY id DESC LIMIT 10", {"uid": uid})
        offers = await database.fetch_all(
            "SELECT id,gem_row_id,gold_requested,status,created_at FROM trade_offers "
            "WHERE sender_uid=:uid OR recipient_uid=:uid ORDER BY id DESC LIMIT 10", {"uid": uid})
        history = [(r["created_at"], f"Рынок #{r['id']} · камень #{r['gem_row_id']} · "
                    f"{r['price_gold']} золота · {r['status']}") for r in rows]
        history.extend((r["created_at"], f"Обмен #{r['id']} · камень #{r['gem_row_id']} · "
                       f"{r['gold_requested']} золота · {r['status']}") for r in offers)
        history.sort(reverse=True)
        if not history:
            await update.message.reply_text("История сделок пока пуста.")
            return
        await update.message.reply_text("🧾 <b>Последние сделки</b>\n" + "\n".join(
            line for _, line in history[:10]), parse_mode="HTML")
        return
    if context.args and context.args[0].lower() == "sell":
        try:
            gem_id, price = int(context.args[1]), int(context.args[2])
            if price < 1:
                raise ValueError
        except (ValueError, IndexError):
            await update.message.reply_text("Формат: /market sell <ID камня> <цена в золоте>")
            return
        now = int(time.time())
        try:
            async with database.get_query_executor(transactional=True) as tx:
                gem = await tx.fetch_one(sa.text(
                    "SELECT id FROM player_gems WHERE id=:gem AND player_uid=:uid AND equipped=FALSE FOR UPDATE"
                ).params(gem=gem_id, uid=uid))
                if not gem:
                    raise ValueError("Свободный камень не найден.")
                row = await tx.fetch_one(sa.text(
                    "INSERT INTO market_listings (seller_uid,gem_row_id,price_gold,created_at,expires_at) "
                    "VALUES (:uid,:gem,:price,:now,:expires) RETURNING id"
                ).params(uid=uid, gem=gem_id, price=price, now=now, expires=now + 7 * 86400))
        except ValueError as exc:
            await update.message.reply_text(str(exc))
            return
        except IntegrityError:
            await update.message.reply_text("Камень уже выставлен на рынке.")
            return
        await community.audit(uid, 0, "market_listed", {"listing_id": row["id"], "gem_id": gem_id, "price": price})
        await update.message.reply_text(f"Лот #{row['id']} выставлен на 7 дней.")
        return
    if context.args and context.args[0].lower() == "buy":
        try:
            listing_id = int(context.args[1])
        except (ValueError, IndexError):
            await update.message.reply_text("Формат: /market buy <ID лота>")
            return
        now = int(time.time())
        try:
            async with database.get_query_executor(transactional=True) as tx:
                listing = await tx.fetch_one(sa.text(
                    "SELECT * FROM market_listings WHERE id=:id AND status='active' AND expires_at>:now FOR UPDATE"
                ).params(id=listing_id, now=now))
                if not listing or listing["seller_uid"] == uid:
                    raise ValueError("Лот недоступен.")
                fee = (listing["price_gold"] * 2 + 99) // 100
                from services.economy import change_balances
                try:
                    await change_balances(tx, uid, {"gold": -(listing["price_gold"] + fee)})
                except ValueError:
                    raise ValueError(f"Нужно {listing['price_gold'] + fee} золота (включая комиссию 2%).") from None
                moved = await tx.fetch_one(sa.text(
                    "UPDATE player_gems SET player_uid=:buyer WHERE id=:gem AND player_uid=:seller "
                    "AND equipped=FALSE AND EXISTS (SELECT 1 FROM market_listings ml WHERE ml.id=:listing "
                    "AND ml.gem_row_id=player_gems.id AND ml.status='active') RETURNING id"
                ).params(buyer=uid, gem=listing["gem_row_id"], seller=listing["seller_uid"], listing=listing_id))
                if not moved:
                    raise ValueError("Камень продавца больше недоступен.")
                await change_balances(tx, listing["seller_uid"], {"gold": listing["price_gold"]})
                await tx.execute(sa.text(
                    "UPDATE market_listings SET status='sold',buyer_uid=:buyer WHERE id=:id"
                ).params(buyer=uid, id=listing_id))
        except ValueError as exc:
            await update.message.reply_text(str(exc))
            return
        await community.audit(uid, listing["seller_uid"], "market_sale", {
            "listing_id": listing_id, "gem_id": listing["gem_row_id"], "price": listing["price_gold"], "fee": fee})
        await community.notify(listing["seller_uid"], f"✅ Ваш лот #{listing_id} продан за {listing['price_gold']} золота.")
        await update.message.reply_text(f"Камень куплен. Комиссия рынка: {fee} золота (2%).")
        return
    rows = await database.fetch_all(
        "SELECT id,seller_uid,gem_row_id,price_gold FROM market_listings "
        "WHERE status='active' AND expires_at>:now ORDER BY id DESC LIMIT 20", {"now": int(time.time())})
    if not rows:
        await update.message.reply_text("Активных лотов нет. Выставить: /market sell <ID камня> <цена>")
        return
    await update.message.reply_text("🛒 <b>Рынок камней</b>\n" + "\n".join(
        f"#{r['id']} · камень #{r['gem_row_id']} · продавец {r['seller_uid']} · {r['price_gold']} золота "
        f"(+2% комиссия) · купить: /market buy {r['id']}" for r in rows), parse_mode="HTML")


async def cmd_clan_season(update: Update, context: ContextTypes.DEFAULT_TYPE):
    season = await database.fetch_one("SELECT id,name FROM game_seasons WHERE status='active' ORDER BY id DESC LIMIT 1")
    if not season:
        await update.message.reply_text("Активного сезона нет.")
        return
    rows = await database.fetch_all(
        "SELECT c.name,s.score,s.kills,s.bosses FROM clan_season_scores s JOIN clans c ON c.id=s.clan_id "
        "WHERE s.season_id=:id ORDER BY s.score DESC,s.clan_id LIMIT 10", {"id": season["id"]})
    lines = [f"🏰 <b>Клановый рейтинг · {html.escape(season['name'])}</b>"]
    lines.extend(f"{i}. {html.escape(r['name'])} — {r['score']} очк. (⚔️ {r['kills']}, 🐉 {r['bosses']})"
                 for i, r in enumerate(rows, 1))
    if not rows:
        lines.append("Пока нет результатов.")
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
        ("audit", cmd_audit), ("contracts", cmd_contracts), ("inbox", cmd_inbox),
        ("market", cmd_market), ("clanseason", cmd_clan_season),
    ):
        app.add_handler(CommandHandler(command, handler))
    app.add_handler(CallbackQueryHandler(callback_trade, pattern=r"^trade_(accept|decline):\d+$"))
    app.add_handler(CallbackQueryHandler(callback_season, pattern="^season_open$"))
    app.add_handler(CallbackQueryHandler(callback_event, pattern="^event_open$"))
    app.add_handler(CallbackQueryHandler(callback_clanmission, pattern="^clanmission_open$"))
