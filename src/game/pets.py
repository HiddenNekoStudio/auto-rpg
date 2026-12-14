"""Питомцы — фасад на services.pet_service (фаза 2).

НЕ ИМПОРТИРУЙТЕ game.pets.ИМЯ НАПРЯМУЮ ИЗ КОДА:
    from services.pet_service import buy_pet, get_equipped, ...

Новый путь: services/pet_service.py
"""

from __future__ import annotations

import services.pet_service as _svc


def __getattr__(name):
    """Прозрачный доступ к атрибутам сервиса (для обратной совместимости)."""
    obj = getattr(_svc, name)
    globals()[name] = obj  # кэшируем на фасад
    return obj
