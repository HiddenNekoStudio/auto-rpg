"""services/movement_service.py — Сервис движения игрока (MovementService).

Вынесен из loops._process_player_tick, чтобы логику перемещения
держать в одном месте:
- блуждание (70% маленький шаг ±move_r, 30% большой шаг ±move_big);
- движение к локации цели закреплённого квеста;
- координаты заворачиваются по cfg.MAP_SIZE.

Сервис мутирует player.x / player.y и возвращает новые координаты.
Порядок вызовов random.* сохранён один в один с исходным кодом,
чтобы seed-детерминизм тика не изменился.
"""

import random

import config as cfg
from data.locations import get_location_coords


class MovementService:
    """Синглтон-сервис движения."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def move(self, player, locked_quest=None, boost: float = 1.0) -> tuple[int, int]:
        """Переместить игрока на один тик и вернуть новые координаты (x, y).

        Args:
            player: Модель игрока (мутируются .x / .y).
            locked_quest: Закреплённый квест с target_location_id или None —
                блуждание.
            boost: Множитель скорости (VIP): шаг = round(1*boost),
                   большой шаг = round(3*boost).

        Returns:
            tuple[int, int]: Новые координаты (player.x, player.y).
        """
        move_r = round(1 * boost)
        move_big = round(3 * boost)

        if locked_quest:
            target_loc_id = locked_quest.target_location_id
            target_x, target_y = get_location_coords(target_loc_id)

            if target_x is not None:
                move_direction = random.choice(["north", "south", "east", "west"])

                if move_direction == "north" and player.y < target_y:
                    player.y = min(player.y + move_r, target_y)
                elif move_direction == "south" and player.y > target_y:
                    player.y = max(player.y - move_r, target_y)
                elif move_direction == "east" and player.x < target_x:
                    player.x = min(player.x + move_r, target_x)
                elif move_direction == "west" and player.x > target_x:
                    player.x = max(player.x - move_r, target_x)
                else:
                    self._wander(player, move_r, move_big)
            # нет координат цели — игрок стоит (поведение исходного кода)
        else:
            self._wander(player, move_r, move_big)

        return player.x, player.y

    def _wander(self, player, move_r: int, move_big: int) -> None:
        """Блуждание: 70% шаг ±move_r, иначе ±move_big (заворот по MAP_SIZE)."""
        move_roll = random.random()
        step = move_r if move_roll < 0.7 else move_big
        player.x = random.randint(player.x - step, player.x + step) % cfg.MAP_SIZE[0]
        player.y = random.randint(player.y - step, player.y + step) % cfg.MAP_SIZE[1]
