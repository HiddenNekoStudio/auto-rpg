# tests/test_tick_scheduler.py — юнит-тесты централизованного TickScheduler.
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import config as cfg
from services.tick_scheduler import TickScheduler


class TestTickScheduler:
    def setup_method(self):
        TickScheduler().reset()

    def test_fires_at_threshold(self):
        s = TickScheduler()
        # INTERVAL=5, порог 2*INTERVAL: срабатывает на 2-м тике.
        assert not s.tick("a", cfg.INTERVAL * 2)
        assert s.get("a") == cfg.INTERVAL
        assert s.tick("a", cfg.INTERVAL * 2)

    def test_resets_on_fire(self):
        s = TickScheduler()
        assert not s.tick("a", cfg.INTERVAL * 2)   # 1-й тик: INTERVAL < 2*INTERVAL
        assert s.get("a") == cfg.INTERVAL
        assert s.tick("a", cfg.INTERVAL * 2)      # 2-й тик: сработал, сброс в 0
        assert s.get("a") == 0
        assert not s.tick("a", cfg.INTERVAL * 2)  # отсчёт начинается заново

    def test_fires_when_interval_reached_immediately(self):
        s = TickScheduler()
        assert s.tick("b", cfg.INTERVAL)  # шаг >= порога на первом тике

    def test_get_and_set(self):
        s = TickScheduler()
        assert s.get("x") == 0
        s.set("x", 7)
        assert s.get("x") == 7

    def test_advance_is_monotonic(self):
        s = TickScheduler()
        base = s.get("m")
        s.advance("m")
        assert s.get("m") == base + cfg.INTERVAL
        s.advance("m")
        assert s.get("m") == base + 2 * cfg.INTERVAL

    def test_counters_are_independent(self):
        s = TickScheduler()
        # Пороги: а — 4 тика (4I), б — 2 тика (2I).
        assert not s.tick("a", cfg.INTERVAL * 4)   # a=5
        assert not s.tick("b", cfg.INTERVAL * 2)   # b=5
        assert not s.tick("a", cfg.INTERVAL * 4)   # a=10
        assert s.tick("b", cfg.INTERVAL * 2)       # b=10 → сработал, b=0
        assert s.get("a") == cfg.INTERVAL * 2      # а продолжает отсчёт: 2I < 4I
        assert not s.tick("a", cfg.INTERVAL * 4)   # a=15
        assert not s.tick("b", cfg.INTERVAL * 2)   # b=5 (не зависит от a)

    def test_reset_zeroes_all(self):
        s = TickScheduler()
        s.set("x", 5)
        s.set("y", 10)
        s.reset()
        assert s.get("x") == 0 and s.get("y") == 0
