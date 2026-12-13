# tests/test_logging_config.py — настройка логирования (core.logging_config).
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.logging_config import configure_logging


class TestConfigureLogging:
    def test_idempotent(self):
        """Повторные вызовы не добавляют новых обработчиков."""
        root = logging.getLogger()
        configure_logging()
        n_handlers = len(root.handlers)
        configure_logging()
        assert len(root.handlers) == n_handlers

    def test_component_levels(self):
        """Пакеты game/loops логгируют на DEBUG (раньше задавалось в bot.py:main)."""
        configure_logging()
        assert logging.getLogger("game").level == logging.DEBUG
        assert logging.getLogger("loops").level == logging.DEBUG

    def test_log_level_env(self, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        configure_logging()
        assert logging.getLogger().level == logging.DEBUG

    def test_unknown_level_falls_back_to_info(self, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "BOGUS")
        configure_logging()
        assert logging.getLogger().level == logging.INFO

    def test_no_log_file_without_env(self, monkeypatch):
        """Без LOG_FILE именованный файл не создаётся (учёт pytest-захвата)."""
        monkeypatch.delenv("LOG_FILE", raising=False)
        configure_logging()
        root = logging.getLogger()
        named_files = [
            h for h in root.handlers
            if isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", None) not in (None, "/dev/null")
        ]
        assert not named_files
