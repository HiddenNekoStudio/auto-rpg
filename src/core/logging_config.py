# core/logging_config.py — единая настройка логирования бота.
"""
core/logging_config.py — единая точка настройки логирования.

Вызывается из config.py при импорте (и идемпотентно повторно в bot.py:main()).
Формат строк не меняется; добавлены: уровень из LOG_LEVEL (INFO по умолчанию),
уровни отдельных пакетов (game/loops → DEBUG) и опциональный файл логов LOG_FILE.
"""

import logging
import os
import sys

# Пакеты, для которых логирование подробнее root-уровня.
_COMPONENT_LEVELS = {
    "game": logging.DEBUG,
    "loops": logging.DEBUG,
}


def configure_logging(stream=None) -> None:
    """Настроить корневой логгер и уровни пакетов (идемпотентно).

    Если обработчиков ещё нет — создаётся StreamHandler на ``stream``
    (иначе поток остаётся прежним: повторный вызов с другим stream не меняет его).
    Уровень читается из LOG_LEVEL, если он задан.
    """
    fmt = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    formatter = logging.Formatter(fmt)

    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(stream or sys.stderr)
        handler.setFormatter(formatter)
        root.addHandler(handler)

    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    root.setLevel(getattr(logging, level_name, logging.INFO))
    for h in root.handlers:
        h.setFormatter(formatter)
        h.setLevel(root.level)

    # Дополнительный файл логов (опционально).
    log_file = os.getenv("LOG_FILE")
    if log_file and not any(isinstance(h, logging.FileHandler) for h in root.handlers):
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.setLevel(root.level)
        root.addHandler(file_handler)

    # Уровни отдельных пакетов (раньше задавались в bot.py:main()).
    for name, lvl in _COMPONENT_LEVELS.items():
        logging.getLogger(name).setLevel(lvl)
