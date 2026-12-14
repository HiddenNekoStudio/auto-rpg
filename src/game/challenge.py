"""Challenge (duel) — фасад на services.challenge_service (фаза 2).

НЕ ИМПОРТИРУЙТЕ game.challenge.ИМЯ НАПРЯМУЮ ИЗ КОДА:
    from services.challenge_service import challenge_opp, get_total_dps

Новый путь: services/challenge_service.py
"""

from __future__ import annotations

import services.challenge_service as _svc


def __getattr__(name):
    """Прозрачный доступ к атрибутам сервиса (для обратной совместимости)."""
    obj = getattr(_svc, name)
    globals()[name] = obj  # кэшируем на фасад
    return obj


