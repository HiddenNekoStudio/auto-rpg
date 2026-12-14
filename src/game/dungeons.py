"""Подземелья — фасад на services.dungeon_service (фаза 2).

НЕ ИМПОРТИРУЙТЕ game.dungeons.ИМЯ НАПРЯМУЮ ИЗ КОДА:
    from services.dungeon_service import load_dungeons, start_run, ...

Новый путь: services/dungeon_service.py
"""

from __future__ import annotations

import services.dungeon_service as _svc


def __getattr__(name):
    """Прозрачный доступ к атрибутам сервиса (для обратной совместимости)."""
    obj = getattr(_svc, name)
    globals()[name] = obj  # кэшируем на фасад
    return obj
