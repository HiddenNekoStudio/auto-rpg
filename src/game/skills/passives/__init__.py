"""
game/skills/passives/__init__.py — публичный API пассивок
"""
from .base import PassiveRegistry, xp_threshold_for_level
from .boss.effects import register_boss_passives
from .effects.player import register_player_passives
from .registry import PASSIVES_JSON

__all__ = [
    "PASSIVES_JSON",
    "PassiveRegistry",
    "init_passives",
    "xp_threshold_for_level",
]


def init_passives() -> None:
    if PassiveRegistry.is_loaded():
        return
    register_player_passives()
    register_boss_passives()
    PassiveRegistry.load_from_json(PASSIVES_JSON)