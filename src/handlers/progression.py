"""Season pass, equipment loadouts and crafting commands."""
import html
import json
import time

import sqlalchemy as sa
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

import config as cfg
from db import Player, database
from services import community_features as community
from services.progression import PASS_MAX_TIER, PASS_SCORE_PER_TIER, claim_season_pass, craft_gem


async def cmd_pass(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if context.args and context.args[0].lower() == "claim":
        try:
            tier = int(context.args[1])
        except (ValueError, IndexError):
            await update.message.reply_text("Формат: /pass claim <уровень 1–10>")
            return
        try:
            claimed = await claim_season_pass(uid, tier)
        except ValueError as exc:
            await update.message.reply_text(str(exc))
            return
        await update.message.reply_text(
            f"Награда уровня {tier} получена." if claimed else "Награда этого уровня уже забрана.")
        return
    now = int(time.time())
    season = await database.fetch_one(
        "SELECT id,name,ends_at FROM game_seasons WHERE status='active' AND starts_at<=:now AND ends_at>:now "
        "ORDER BY id DESC LIMIT 1", {"now": now})
    if not season:
        await update.message.reply_text("Сейчас сезонный пропуск недоступен.")
        return
    score = int(await database.fetch_val(
        "SELECT score FROM season_scores WHERE season_id=:season AND player_uid=:uid",
        {"season": season["id"], "uid": uid}) or 0)
    tier = min(PASS_MAX_TIER, score // PASS_SCORE_PER_TIER)
    claimed_rows = await database.fetch_all(
        "SELECT tier FROM season_pass_claims WHERE season_id=:season AND player_uid=:uid",
        {"season": season["id"], "uid": uid})
    claimed = {row["tier"] for row in claimed_rows}
    lines = [f"🎟 <b>Сезонный пропуск: {html.escape(season['name'])}</b>",
             f"Очки сезона: {score} · уровень пропуска: {tier}/{PASS_MAX_TIER}",
             "Уровни: каждые 100 очков · награда: 100×уровень золота и столько же токенов."]
    for level in range(1, PASS_MAX_TIER + 1):
        state = "получено" if level in claimed else "доступно" if tier >= level else "закрыто"
        lines.append(f"{level}. {state} · /pass claim {level}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_loadout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not context.args or context.args[0].lower() == "list":
        rows = await database.fetch_all(
            "SELECT name,updated_at FROM equipment_presets WHERE player_uid=:uid ORDER BY name", {"uid": uid})
        await update.message.reply_text(
            "Сохранённые комплекты:\n" + ("\n".join(f"• {html.escape(r['name'])}" for r in rows) or "пока нет")
            + "\nКоманды: /loadout save <название>, /loadout apply <название>, /loadout delete <название>")
        return
    action, name = context.args[0].lower(), " ".join(context.args[1:]).strip()
    if action not in {"save", "apply", "delete"} or not name or len(name) > 32:
        await update.message.reply_text("Формат: /loadout save|apply|delete <название>")
        return
    if action == "save":
        player = await Player.objects.get_or_none(uid=uid)
        if not player:
            await update.message.reply_text("Сначала зарегистрируйтесь через /start.")
            return
        slots = {slot: getattr(player, slot) or {} for slot in cfg.WEAPON_SLOTS}
        await database.execute(
            "INSERT INTO equipment_presets (player_uid,name,slots,updated_at) VALUES (:uid,:name,:slots,:now) "
            "ON CONFLICT (player_uid,name) DO UPDATE SET slots=EXCLUDED.slots,updated_at=EXCLUDED.updated_at",
            {"uid": uid, "name": name, "slots": json.dumps(slots, ensure_ascii=False), "now": int(time.time())})
        await community.audit(uid, uid, "equipment_preset_saved", {"name": name})
        await update.message.reply_text(f"Комплект «{name}» сохранён.")
        return
    if action == "delete":
        result = await database.fetch_val(
            "DELETE FROM equipment_presets WHERE player_uid=:uid AND name=:name RETURNING name",
            {"uid": uid, "name": name})
        await update.message.reply_text("Комплект удалён." if result else "Комплект не найден.")
        return
    row = await database.fetch_one(
        "SELECT slots FROM equipment_presets WHERE player_uid=:uid AND name=:name", {"uid": uid, "name": name})
    if not row:
        await update.message.reply_text("Комплект не найден.")
        return
    slots = row["slots"]
    if isinstance(slots, str):
        try:
            slots = json.loads(slots)
        except json.JSONDecodeError:
            slots = None
    if not isinstance(slots, dict) or set(slots) != set(cfg.WEAPON_SLOTS):
        await update.message.reply_text("Сохранённый комплект повреждён; обратитесь к администратору.")
        return
    player = await Player.objects.get_or_none(uid=uid)
    if not player:
        await update.message.reply_text("Игрок не найден.")
        return
    for slot, item in slots.items():
        if not isinstance(item, dict):
            await update.message.reply_text("Сохранённый комплект повреждён; обратитесь к администратору.")
            return
        setattr(player, slot, item)
    await player.update(_columns=list(cfg.WEAPON_SLOTS))
    await community.audit(uid, uid, "equipment_preset_applied", {"name": name})
    await update.message.reply_text(f"Комплект «{name}» надет.")


async def cmd_craft(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    shards = int(await database.fetch_val(
        "SELECT quantity FROM player_materials WHERE player_uid=:uid AND material_id='arcane_shard'", {"uid": uid}) or 0)
    if not context.args or context.args[0].lower() == "materials":
        await update.message.reply_text(
            f"🧰 Осколки арканы: {shards}\nРецепт: /craft gem — 25 осколков и 500 золота → случайный камень.")
        return
    if context.args[0].lower() != "gem":
        await update.message.reply_text("Пока доступен рецепт: /craft gem")
        return
    try:
        gem_id, row_id = await craft_gem(uid)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return
    from game.gems import get_gem_config
    info = get_gem_config(gem_id) or {}
    await update.message.reply_text(
        f"🔨 Создан камень: {html.escape(str(info.get('name_ru', gem_id)))} · ID #{row_id}")


async def cmd_clan_achievements(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from db import ClanMember
    member = await ClanMember.objects.filter(player_uid=update.effective_user.id).get_or_none()
    if not member:
        await update.message.reply_text("Сначала вступите в клан.")
        return
    rows = await database.fetch_all(
        "SELECT achievement_key,progress,completed_at FROM clan_achievements WHERE clan_id=:id ORDER BY achievement_key",
        {"id": member.clan_id})
    progress = {row["achievement_key"]: row for row in rows}
    specs = (("kill_100", "100 побед над монстрами", 100, "10 000 золота"),
             ("boss_10", "10 побед над боссами", 10, "25 000 золота"))
    lines = ["🏅 <b>Достижения клана</b>"]
    for key, label, target, prize in specs:
        row = progress.get(key)
        amount = row["progress"] if row else 0
        state = "получено" if row and row["completed_at"] else f"{amount}/{target}"
        lines.append(f"{label}: {state} · награда в банк: {prize}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("pass", cmd_pass))
    app.add_handler(CommandHandler("loadout", cmd_loadout))
    app.add_handler(CommandHandler("craft", cmd_craft))
    app.add_handler(CommandHandler("clanachievements", cmd_clan_achievements))
