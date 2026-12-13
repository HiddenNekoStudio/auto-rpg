"""
test_bot_wiring.py — настоящий bot.main() регистрирует хендлеры дневника героя.

bot.py регистрирует модули вручную (handlers.register_all там не вызывается),
поэтому новый модуль легко забыть подключить: команда молча ничего не делает.
"""
import asyncio
from unittest.mock import patch

from telegram.ext import Application, CallbackQueryHandler, CommandHandler

import bot
import config as cfg

FAKE_TOKEN = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"


def _build_app():
    asyncio.set_event_loop(asyncio.new_event_loop())
    captured = {}

    def fake_run_polling(self, *args, **kwargs):
        captured["app"] = self
        captured["run_polling_kwargs"] = kwargs

    with patch.object(Application, "run_polling", fake_run_polling), \
         patch.object(bot, "init_db", lambda: None), \
         patch.object(cfg, "TELEGRAM_TOKEN", FAKE_TOKEN):
        bot.main()
    return captured["app"], captured["run_polling_kwargs"]


def _collect(app):
    commands, patterns = [], []
    for group in app.handlers.values():
        for handler in group:
            if isinstance(handler, CommandHandler):
                commands.extend(handler.commands)
            elif isinstance(handler, CallbackQueryHandler) and handler.pattern:
                patterns.append(handler.pattern.pattern)
    return commands, patterns


def test_main_registers_journal_commands_and_callbacks():
    app, _ = _build_app()
    commands, patterns = _collect(app)

    for command in ("journal", "bestiary", "nemesis", "spellbook", "mystats", "respec"):
        assert command in commands
    assert "^codex_" in patterns
    # Кнопки встречи с монстром [Забить]/[Пропустить] убраны: плагин monster_encounters
    # теперь ведёт авто-бой через on_game_tick, callback-хендлеров не регистрирует.


def test_main_registers_no_duplicate_commands():
    app, _ = _build_app()
    commands, _ = _collect(app)

    duplicates = sorted({c for c in commands if commands.count(c) > 1})
    assert duplicates == []


def test_main_sets_explicit_long_poll_timeout():
    _, run_polling_kwargs = _build_app()
    assert run_polling_kwargs["timeout"] == cfg.TELEGRAM_POLL_TIMEOUT
