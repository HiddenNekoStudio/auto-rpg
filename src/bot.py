"""
bot.py - Telegram AutoRPG
Полный порт Discord AutoRPG на python-telegram-bot v20+

Запуск:
    pip install -r requirements.txt
    python bot.py
"""

import asyncio
import logging
import os
from pathlib import Path

from telegram import Bot
from telegram.ext import Application, ApplicationBuilder

import config as cfg

# Re-export для legacy-импортов вида `from bot import ctime, item_string, ...`
from services import ctime, format_short, item_string  # noqa: F401

logger = logging.getLogger(__name__)
# httpx logs full request URLs at INFO; Telegram Bot API URLs include the bot
# token. Keep those credentials out of Docker logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Глобальный экземпляр бота (доступен после старта)
_bot_instance: Bot | None = None
_community_expiry_task: asyncio.Task | None = None
_game_loops_task: asyncio.Task | None = None

def get_bot() -> Bot | None:
    """Получить экземпляр бота. Возвращает None до старта."""
    return _bot_instance

# ──────────────────────────────────────────────
# Вспомогательные функции (общие для всех модулей)
# ──────────────────────────────────────────────

# Импортируем из services для избежания дублирования


def readfile(e: str) -> list[str]:
    """Читает события/квесты из текстовых файлов."""
    root_dir = Path(__file__).parent
    if cfg.HOLIDAY > 0:
        folder = cfg.HOLIDAY_LIST[cfg.HOLIDAY - 1]
        file = root_dir / "txtfiles" / folder / f"{e}_{folder}.txt"
    else:
        file = root_dir / "txtfiles" / f"{e}.txt"
    with open(file, encoding="utf-8") as f:
        return [i.rstrip() for i in f if i.strip()]


async def send_to_players(bot: Bot, text: str, player_uids: list = None,
                          parse_mode: str = "Markdown", reply_markup=None,
                          force: bool = False) -> int:
    """
    Отправляет сообщение напрямую в личку игрокам.
    Если player_uids не указан — шлёт всем онлайн-игрокам.
    Если указан — только перечисленным uid.
    Автоматически повторяет при сетевых ошибках.
    Отправка конкурентная через asyncio.gather.
    force=True — игнорирует optin игрока (для админ-команд).
    """
    import asyncio

    from db import Player
    from services.notifications import send_to_player
    if force:
        if player_uids is None:
            players = await Player.objects.all(online=True)
            uids = [p.uid for p in players]
        else:
            uids = player_uids
    elif player_uids is None:
        players = await Player.objects.filter(online=True, optin=True).all()
        uids = [p.uid for p in players]
    else:
        players = await Player.objects.filter(uid__in=player_uids, optin=True).all()
        uids = [p.uid for p in players]

    if not force and uids:
        try:
            from db import database
            disabled = await database.fetch_all(
                "SELECT player_uid FROM player_preferences WHERE notifications_enabled=FALSE"
            )
            opted_out = {row["player_uid"] for row in disabled}
            uids = [uid for uid in uids if uid not in opted_out]
        except Exception:
            logging.exception("Could not load notification preferences; continuing delivery")

    async def _send_one(uid: int) -> bool:
        return bool(await send_to_player(
            bot, uid, text, parse_mode=parse_mode, reply_markup=reply_markup,
            check_preferences=False))

    results = await asyncio.gather(*[_send_one(uid) for uid in uids])
    return sum(bool(result) for result in results)


# Алиасы для обратной совместимости
async def send_to_game(bot: Bot, text: str, parse_mode: str = "Markdown") -> None:
    await send_to_players(bot, text, parse_mode=parse_mode)

async def send_to_announce(bot: Bot, text: str, parse_mode: str = "Markdown") -> None:
    await send_to_players(bot, text, parse_mode=parse_mode)


# ──────────────────────────────────────────────
# Импорт модулей после объявления вспомогательных функций
# ──────────────────────────────────────────────

def init_db():
    """Применяет миграции Alembic."""
    from pathlib import Path

    from alembic.config import Config

    from alembic import command

    alembic_cfg_path = Path(__file__).parent.parent / "alembic.ini"
    if not alembic_cfg_path.exists():
        logging.warning("alembic.ini not found, skipping migrations")
        return

    alembic_cfg = Config(str(alembic_cfg_path))

    script_dir = Path(__file__).parent.parent / "alembic"
    alembic_cfg.set_main_option("script_location", str(script_dir))

    command.upgrade(alembic_cfg, "head")
    logging.info("Alembic migrations applied successfully")


async def post_init(app: Application) -> None:
    """Вызывается после старта бота — подключаем БД, задаём команды и запускаем циклы."""
    global _bot_instance, _community_expiry_task, _game_loops_task
    from db import database
    from game.activity import reconcile_stale_activities
    from game.bosses import init_bosses
    from game.states import StateManager
    from health import set_db_connected
    
    _bot_instance = app.bot

    # This confirms the exact bot account without printing the secret token.
    me = await app.bot.get_me()
    logger.info("Telegram bot authorized as @%s (id=%s)", me.username or "<no username>", me.id)
    
    await database.connect()
    set_db_connected(True)

    try:
        await reconcile_stale_activities()
    except Exception as e:
        logger.warning(f"Activity cleanup failed (non-fatal): {e}")
    
    try:
        await init_bosses()
    except Exception as e:
        logger.warning(f"Boss init failed (non-fatal): {e}")
    
    try:
        stuck_count = await StateManager.resolve_stuck_players()
        if stuck_count > 0:
            logger.warning(f"Resolved {stuck_count} stuck players from previous session")
    except Exception as e:
        logger.warning(f"State cleanup failed (non-fatal): {e}")

    # Устанавливаем ТОЛЬКО публичные команды (админ-команды скрыты)
    # Не критично при неудаче — бот работает и без автогенерации списка команд
    from telegram import BotCommand
    _ru_cmds = [
        BotCommand("start",   "Главное меню"),
        BotCommand("profile", "Твой профиль"),
        BotCommand("quest",   "Текущий квест"),
        BotCommand("passives","Пассивные навыки"),
        BotCommand("help",    "Список команд"),
        BotCommand("starshop","Star Магазин"),
        BotCommand("daily",   "Ежедневная награда"),
        BotCommand("clan",    "Кланы"),
        BotCommand("pets",    "Питомцы"),
        BotCommand("hunt",    "Охота"),
        BotCommand("journal", "Дневник героя"),
        BotCommand("season", "Сезонный рейтинг"),
        BotCommand("clanmission", "Задание клана"),
        BotCommand("trade", "Предложить обмен"),
        BotCommand("trades", "Предложения обмена"),
        BotCommand("notify", "Настройки уведомлений"),
        BotCommand("event", "Активные события"),
        BotCommand("contracts", "Контракты недели"),
        BotCommand("inbox", "Награды в почте"),
        BotCommand("market", "Рынок камней"),
        BotCommand("clanseason", "Клановый рейтинг"),
        BotCommand("pass", "Сезонный пропуск"),
        BotCommand("loadout", "Комплекты экипировки"),
        BotCommand("craft", "Крафт и материалы"),
        BotCommand("clanachievements", "Достижения клана"),
    ]
    _en_cmds = [
        BotCommand("start",   "Main menu"),
        BotCommand("profile", "Your profile"),
        BotCommand("quest",   "Current quest"),
        BotCommand("passives","Passive skills"),
        BotCommand("help",    "Command list"),
        BotCommand("starshop","Star Shop"),
        BotCommand("daily",   "Daily reward"),
        BotCommand("clan",    "Clans"),
        BotCommand("pets",    "Pets"),
        BotCommand("hunt",    "Hunting"),
        BotCommand("journal", "Hero's journal"),
        BotCommand("season", "Season leaderboard"),
        BotCommand("clanmission", "Clan mission"),
        BotCommand("trade", "Offer a trade"),
        BotCommand("trades", "Trade offers"),
        BotCommand("notify", "Notification settings"),
        BotCommand("event", "Active events"),
        BotCommand("contracts", "Weekly contracts"),
        BotCommand("inbox", "Reward inbox"),
        BotCommand("market", "Gem market"),
        BotCommand("clanseason", "Clan leaderboard"),
        BotCommand("pass", "Season pass"),
        BotCommand("loadout", "Equipment presets"),
        BotCommand("craft", "Crafting and materials"),
        BotCommand("clanachievements", "Clan achievements"),
    ]
    for cmds, lang in ((_ru_cmds, "ru"), (_en_cmds, "en")):
        try:
            await app.bot.set_my_commands(cmds, language_code=lang)
        except Exception as e:
            logger.warning(f"set_my_commands ({lang}) failed (non-fatal): {e}")

    # Запускаем HTTP сервер для healthcheck в том же event loop
    from health import start_http_server
    health_port = int(__import__("os").environ.get("HEALTH_PORT", "8080"))
    await start_http_server(health_port, app.bot)

    # Инициализируем EventBus обработчики
    from services.event_handlers import init_event_handlers
    init_event_handlers(app.bot)

    from services.community_features import event_expiry_loop
    from services.community_features import init as init_community_features
    await init_community_features(app.bot)

    # Сервис прогресса квестов: подписывается на события EventBus
    # (monster_defeated / boss_defeated / xp_gained) и атомарно двигает прогресс.
    try:
        from services.quest_service import QuestService
        QuestService()  # ленивое создание + подписка на события
        logger.info("QuestService initialized")
    except Exception as e:
        logger.warning(f"QuestService init failed (non-fatal): {e}")

    # Загружаем плагины (импортируем модули для активации декораторов)

    # plugins.clans — демо-заглушка, не грузим в проде (дублирует registry пример)
    # plugins.shop / vip_shop / stars_shop — не через реестр, а через register_*_handlers
    from plugins.registry import PluginRegistry
    
    await PluginRegistry.load_all()
    logger.info(f"Plugins loaded: {PluginRegistry.list_loaded()}")
    
    # Запускаем игровые циклы
    from loops import start_loops
    _game_loops_task = await start_loops(app)

    # post_init runs before Application.start(); app.create_task() here triggers
    # a PTB warning. Manage this long-lived task directly and stop it in post_shutdown.
    if _community_expiry_task is None or _community_expiry_task.done():
        _community_expiry_task = asyncio.create_task(event_expiry_loop(), name="community-event-expiry")


async def post_shutdown(app: Application) -> None:
    """Вызывается при завершении — отключаем БД."""
    global _community_expiry_task, _game_loops_task
    for task in (_community_expiry_task, _game_loops_task):
        if task is None:
            continue
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Background task failed during shutdown: %s", task.get_name())
    _community_expiry_task = None
    _game_loops_task = None
    from health import set_db_connected
    set_db_connected(False)
    from db import database
    await database.disconnect()


def main():
    # Логирование настраивается централизованно (core.logging_config, первичный вызов в config.py).
    from core.logging_config import configure_logging
    configure_logging()

    config_path = Path(__file__).parent / "config.py"
    if not config_path.exists():
        return logging.error("Файл config.py не найден!")

    if not cfg.TELEGRAM_TOKEN:
        return logging.error("Укажите TELEGRAM_TOKEN в .env файле!")

    # БД создаём синхронно до старта event loop
    init_db()

    from core.errors import global_error_handler
    from core.shutdown import GracefulShutdown, HealthChecker
    from handlers import admin, alignment, community, hunting, jobs, listeners, maps, user

    # Compose expands disabled VPN proxy variables to empty strings. HTTPX
    # treats an empty proxy URL as invalid, so remove blank proxy variables to
    # make its normal direct-connection behavior apply.
    for proxy_env in (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
        "http_proxy", "https_proxy", "all_proxy",
    ):
        if not os.environ.get(proxy_env, "").strip():
            os.environ.pop(proxy_env, None)

    builder = ApplicationBuilder().token(cfg.TELEGRAM_TOKEN)

    proxy_url = cfg.TELEGRAM_PROXY or None
    from telegram.request import HTTPXRequest

    # PTB keeps getUpdates on a separate request instance.  Configure it for
    # both direct and proxied deployments: its read timeout must exceed the
    # long-poll duration, and a proxy must be applied to both request paths.
    request = HTTPXRequest(
        proxy=proxy_url,
        connect_timeout=cfg.TELEGRAM_TIMEOUT,
        read_timeout=cfg.TELEGRAM_TIMEOUT,
        write_timeout=cfg.TELEGRAM_TIMEOUT,
    )
    get_updates_request = HTTPXRequest(
        proxy=proxy_url,
        connect_timeout=cfg.TELEGRAM_TIMEOUT,
        read_timeout=max(cfg.TELEGRAM_TIMEOUT, cfg.TELEGRAM_POLL_TIMEOUT + 5),
        write_timeout=cfg.TELEGRAM_TIMEOUT,
    )
    builder = builder.request(request).get_updates_request(get_updates_request)
    if proxy_url:
        logging.info("Используется прокси: %s", proxy_url.split("@")[-1] if "@" in proxy_url else "установлен")

    app = (
        builder
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # Graceful shutdown
    shutdown = GracefulShutdown(app)
    shutdown.register()
    
    # Healthchecker
    health = HealthChecker(app)

    # Global error handler — бот не падает при ошибках
    app.add_error_handler(global_error_handler)

    # Middleware — о��новляет lastlogin и online=True при любом взаимодействии
    import datetime as _dt

    from telegram.ext import ApplicationHandlerStop, TypeHandler

    from db import Player as _Player

    async def update_activity(update, context):
        u = update.effective_user
        if u:
            p = await _Player.objects.get_or_none(uid=u.id)
            if p:
                p.lastlogin = int(_dt.datetime.today().timestamp())
                p.online = True
                await p.update(_columns=["lastlogin", "online"])

    app.add_handler(TypeHandler(object, update_activity), group=-1)

    # Rate limiting — TTLCache вместо mutable dict
    # ПОЧЕМУ: TTLCache — автоматическая очистка, потокобезопасность
    from core.cache import TTLCache
    
    _user_message_time = TTLCache(ttl=1.0, maxsize=10000)

    async def rate_limit_middleware(update, context):
        if not update.effective_user:
            return
        uid = str(update.effective_user.id)
        
        # Проверяем — если None, можно обрабатывать
        if _user_message_time.get(uid) is not None:
            raise ApplicationHandlerStop  # Stop this update before gameplay handlers
        
        # Устанавливаем flag
        _user_message_time.set(uid, True)

    app.add_handler(TypeHandler(object, rate_limit_middleware), group=-2)

    user.register(app)
    alignment.register(app)
    jobs.register(app)
    listeners.register(app)
    admin.register(app)
    maps.register_handlers(app)
    hunting.register(app)
    import handlers.bosses as bosses
    bosses.register_handlers(app)
    import handlers.quests as quests
    quests.register_handlers(app)
    import handlers.daily as daily
    daily.register(app)
    import handlers.clans as clans
    clans.register(app)
    import handlers.pets as pets
    pets.register(app)
    import handlers.dungeons as dungeons
    dungeons.register(app)
    import handlers.arena as arena
    arena.register(app)
    import handlers.gems as gems
    gems.register(app)
    import handlers.achievements as achievements
    achievements.register(app)
    import handlers.titles as titles
    titles.register(app)
    import handlers.raid as raid
    raid.register(app)
    import handlers.battle as battle
    battle.register(app)
    import handlers.codex as codex
    codex.register(app)
    from plugins.shop import register_shop_handlers
    register_shop_handlers(app)
    from plugins.vip_shop import register_vip_handlers
    register_vip_handlers(app)
    from plugins.stars_shop import register_stars_handlers
    register_stars_handlers(app)
    
    from plugins.passive_skills import register_passive_handlers
    register_passive_handlers(app)
    community.register(app)
    from handlers import progression
    progression.register(app)


    from game.skills.passives import init_passives
    init_passives()
    
    logging.info("Запуск %s v%s", cfg.GAME_NAME, cfg.VERSION)
    # run_polling управляет своим event loop — НЕ оборачиваем в asyncio.run()
    # bootstrap_retries: повторить загрузку при сетевых ошибках (PTB 22.x по умолчанию 0 = краш)
    app.run_polling(
        drop_pending_updates=True,
        bootstrap_retries=cfg.TELEGRAM_BOOTSTRAP_RETRIES,
        timeout=cfg.TELEGRAM_POLL_TIMEOUT,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
