# services/tick_scheduler.py
"""services/tick_scheduler.py — Центральный планировщик тиков (TickScheduler).

Единый источник счётчиков всех игровых лупов, которые раньше были
модульными переменными в src/loops.py:

    _token_counter, _global_event_counter, _monster_counter,
    _boss_respawn_counter, _quest_cleanup_counter, _online_time_counter,
    _daily_quest_counter, _pet_counter, _clan_boss_spawn_counter

Семантика (идентична старым счётчикам):

- ``tick(name, interval)`` — инкремент на ``cfg.INTERVAL``; при достижении
  порога счётчик сбрасывается в 0 и возвращается True (тело тика выполняется);
- ``get(name)`` / ``set(name, value)`` — явное чтение/запись
  (например, форсировать повтор через N тиков после DB-ошибки);
- ``advance(name)`` — инкремент без порога (монотонный счётчик для
  passive-скиллов: старый _monster_counter);
- ``reset()`` — обнулить всё (хелпер для тестов).

Счётчики живут в процессе и не персистятся в БД.
"""

import config as cfg


class TickScheduler:
    """Планировщик тиков — синглтон."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        self._counters: dict[str, int] = {}

    def tick(self, name: str, interval: int) -> bool:
        """Шагнуть счётчик ``name`` и вернуть True, если достигнут ``interval``.

        При достижении порога счётчик сбрасывается в 0 (старая семантика).
        """
        count = self._counters.get(name, 0) + cfg.INTERVAL
        fired = count >= interval
        self._counters[name] = 0 if fired else count
        return fired

    def get(self, name: str) -> int:
        """Текущее значение счётчика без шага."""
        return self._counters.get(name, 0)

    def set(self, name: str, value: int) -> None:
        """Явно установить счётчик (например, форсировать повтор при сбое)."""
        self._counters[name] = value

    def advance(self, name: str) -> None:
        """Шагнуть счётчик без проверки порога (монотонный отсчёт)."""
        self._counters[name] = self._counters.get(name, 0) + cfg.INTERVAL

    def reset(self) -> None:
        """Обнулить все счётчики (хелпер для тестов)."""
        self._counters.clear()
