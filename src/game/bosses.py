"""
game/bosses.py — Фасад на services/boss_service.py (Фаза 2).

Вся логика боссов перенесена в services/boss_service.py. Этот модуль не
содержит логики — он лишь лениво перенаправляет имена туда, чтобы старые
`from game.bosses import ...` продолжали работать без изменений (в т.ч. для
_имён). Не добавляйте сюда новую логику: новые функции пишутся в
services/boss_service.py.
"""


def __getattr__(name):
    """Ленивое перенаправление на services.boss_service."""
    import services.boss_service as bs

    if hasattr(bs, name):
        return getattr(bs, name)
    raise AttributeError(name)
