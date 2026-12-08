"""
core/__init__.py — Core package

Чистая бизнес-логика без зависимостей от Telegram/БД.
"""
from .loot import (
    AMULETS,
    BOOTS,
    CHESTS,
    CONDITIONS,
    GLOVES,
    HELMETS,
    PREFIXES,
    QUALITIES,
    RINGS,
    SHIELDS,
    SLOTS_DATA,
    SUFFIXES,
    WEAPONS,
    generate_item_data,
    get_random_slot,
    is_item_better,
    is_rare_drop,
)

__all__ = [
    "AMULETS",
    "BOOTS",
    "CHESTS",
    "CONDITIONS",
    "GLOVES",
    "HELMETS",
    "PREFIXES",
    "QUALITIES",
    "RINGS",
    "SHIELDS",
    "SLOTS_DATA",
    "SUFFIXES",
    "WEAPONS",
    "generate_item_data",
    "get_random_slot",
    "is_item_better",
    "is_rare_drop",
]