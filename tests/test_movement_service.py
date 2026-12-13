"""
Unit-тесты MovementService (src/services/movement_service.py).

Ключевой критерий — детерминизм: при одинаковом random.seed() и исходных
координатах сервис даёт идентичный результат (порядок вызовов random.*
сохранён 1:1 при выносе из loops._process_player_tick).
"""
import os
import random
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import config as cfg
from services.movement_service import MovementService


def make_player(x=10, y=10):
    p = MagicMock()
    p.x = x
    p.y = y
    return p


class TestWander:
    def test_deterministic_with_seed(self):
        for seed in (7, 42, 1337):
            random.seed(seed)
            a = MovementService().move(make_player(10, 10), None, boost=1.0)
            random.seed(seed)
            b = MovementService().move(make_player(10, 10), None, boost=1.0)
            assert a == b

    def test_coordinates_wrapped_in_map(self):
        p = make_player(x=cfg.MAP_SIZE[0] - 2, y=cfg.MAP_SIZE[1] - 2)  # у края карты
        for _ in range(200):
            coords = MovementService().move(p, None, boost=1.0)
            assert 0 <= coords[0] < cfg.MAP_SIZE[0]
            assert 0 <= coords[1] < cfg.MAP_SIZE[1]

    def test_step_bounded_by_boost(self):
        # Шаг не превышает round(1*boost) (малый) / round(3*boost) (большой);
        # итоговая величина на тик — не более round(3*boost).
        for seed in range(10):
            random.seed(seed)
            p = make_player(50, 50)
            dx, dy = MovementService().move(p, None, boost=2.0)
            assert max(abs(dx - 50), abs(dy - 50)) <= round(3 * 2.0)

    def test_boost_changes_step_distribution(self):
        # Суммарный разброс шагов с boost=2 шире, чем с boost=1.
        def run(boost):
            deltas = []
            for seed in range(200):
                random.seed(seed)
                p = make_player(50, 50)
                dx, dy = MovementService().move(p, None, boost=boost)
                deltas.append(abs(dx - 50) + abs(dy - 50))
            return set(deltas)

        assert run(2.0) != run(1.0)


class TestQuestTarget:
    def test_moves_toward_target_when_direction_matches(self):
        quest = MagicMock()
        quest.target_location_id = "loc_1"

        # Направление фиксировано на north: игрок ниже цели → шаг вверх.
        # Патчим get_location_coords в самом модуле сервиса (импорт сделан при загрузке).
        with patch("services.movement_service.get_location_coords", lambda lid: (50, 50)), \
             patch("random.choice", lambda seq: "north"):
            p = make_player(x=10, y=10)
            for _ in range(5):
                MovementService().move(p, quest, boost=1.0)
        assert p.y == 15 and p.x == 10

    def test_clamps_at_target(self):
        quest = MagicMock()
        quest.target_location_id = "loc_1"
        with patch("services.movement_service.get_location_coords", lambda lid: (50, 20)), \
             patch("random.choice", lambda seq: "north"):
            p = make_player(x=10, y=18)
            MovementService().move(p, quest, boost=2.0)  # шаг round(1*2)=2, цель y=20
        assert p.y == 20  # не проходит дальше цели

    def test_no_coords_means_no_move(self):
        quest = MagicMock()
        quest.target_location_id = "loc_1"
        with patch("services.movement_service.get_location_coords", lambda lid: (None, None)):
            p = make_player(x=10, y=10)
            coords = MovementService().move(p, quest, boost=1.0)
        assert coords == (10, 10)
