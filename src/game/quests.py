"""
game/quests.py — Фасад на services/quest_service.py (Фаза 2).

Вся логика квестов перенесена в services/quest_service.py. Этот модуль не
содержит логики — он лишь лениво перенаправляет имена туда, чтобы старые
`from game.quests import ...` продолжали работать без изменений (в т.ч. для
_имён). Не добавляйте сюда новую логику: новые функции пишутся в
services/quest_service.py.
"""


def __getattr__(name):
    """Ленивое перенаправление на services.quest_service."""
    import services.quest_service as qs

    if hasattr(qs, name):
        return getattr(qs, name)
    raise AttributeError(name)
