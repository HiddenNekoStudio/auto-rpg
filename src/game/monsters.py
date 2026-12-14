"""
game/monsters.py — Фасад на services/monster_service.py (Фаза 2).

Вся логика встреч с монстрами перенесена в services/monster_service.py.
Этот модуль не содержит логики — лишь лениво перенаправляет имена туда, чтобы
старые `from game.monsters import ...` продолжали работать без изменений
(encounter_one/encounter_all/encounter/spawn_all и ре-экспорт get_total_dps /
invalidate_dps_cache из core.dps). Не добавляйте сюда новую логику: новые
функции пишутся в services/monster_service.py.
"""


def __getattr__(name):
    """Ленивое перенаправление на services.monster_service."""
    import services.monster_service as ms

    if hasattr(ms, name):
        return getattr(ms, name)
    raise AttributeError(name)
