"""
game/hunting.py — Фасад на services/hunting_service.py (Фаза 2).

Вся логика охоты перенесена в services/hunting_service.py. Этот модуль не
содержит логики — он лишь лениво перенаправляет имена туда, чтобы старые
`from game.hunting import ...` продолжали работать без изменений (в т.ч. для
_имён). Не добавляйте сюда новую логику: новые функции пишутся в
services/hunting_service.py.
"""


def __getattr__(name):
    """Ленивое перенаправление на services.hunting_service."""
    import services.hunting_service as hs

    if hasattr(hs, name):
        return getattr(hs, name)
    raise AttributeError(name)
