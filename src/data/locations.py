"""
data/locations.py — система локаций мира
"""
import json
import logging
from pathlib import Path
from functools import lru_cache
from typing import Optional

LOCATIONS_FILE = Path(__file__).parent / "locations.json"
_locations_cache = None

def load_locations(quest_only: bool = False) -> list:
    """Загрузить все локации."""
    global _locations_cache
    if _locations_cache is None:
        try:
            data = json.loads(LOCATIONS_FILE.read_text())
            _locations_cache = data.get("locations", [])
        except Exception:
            _locations_cache = []
    
    if quest_only:
        return [loc for loc in _locations_cache if loc.get("quest_enabled", False)]
    return _locations_cache

def load_all_locations() -> list:
    """Загрузить все локации (алиас)."""
    return load_locations()

def find_location(x: int, y: int, radius: int = 50) -> Optional[dict]:
    return _find_location_cached(int(x), int(y), int(radius))


@lru_cache(maxsize=4096)
def _find_location_cached(x: int, y: int, radius: int) -> Optional[dict]:
    """Найти локацию по координатам (с учётом радиуса)."""
    locations = load_locations()
    best = None
    best_dist = float("inf")
    for loc in locations:
        dist = abs(loc["x"] - x) + abs(loc["y"] - y)
        if dist <= radius and dist < best_dist:
            best_dist = dist
            best = loc
    return best

def get_location_name(x: int, y: int, lang: str = "ru") -> str:
    """Получить название локации или координаты."""
    loc = find_location(x, y)
    if loc:
        return loc.get(f"name_{lang}", loc.get("name_en", ""))
    return ""

def get_location_emoji(loc_type: str) -> str:
    """Получить эмодзи по типу локации."""
    emojis = {
        "city": "🏰",
        "capital": "👑",
        "village": "🏘️",
        "mine": "⛏️",
        "lake": "🌊",
        "mountain": "🏔️",
        "forest": "🌲",
        "meadow": "🌿",
        "swamp": "🐊",
        "desert": "🏜️",
        "ruins": "🏚️",
        "tower": "🗼",
        "castle": "🏯",
        "temple": "⛩️",
        "dungeon": "👹",
        "lair": "🐉",
        "port": "⚓",
        "farm": "🌾",
        "tavern": "🍺",
        "cemetery": "🪦",
        "hut": "🛖",
        "gate": "⛩️",
        "bridge": "🌉",
        "river": "🌊",
        "outpost": "🏹",
        "shrine": "⛩️",
    }
    return emojis.get(loc_type, "📍")

def format_location(x: int, y: int, lang: str = "ru") -> str:
    """Форматировать строку локации для профиля."""
    loc = find_location(x, y)
    if loc:
        emoji = get_location_emoji(loc.get("type", ""))
        name = loc.get(f"name_{lang}", loc.get("name_en", ""))
        return f"{emoji} {name}"
    return ""

def get_location_coords(location_id: str) -> tuple:
    """Получить координаты (x, y) по ID локации."""
    locations = load_locations()
    for loc in locations:
        if loc.get("id") == location_id:
            return loc.get("x", 0), loc.get("y", 0)
    return None, None