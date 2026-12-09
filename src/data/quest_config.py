"""
data/quest_config.py — Конфигурация системы квестов
Автоматическая загрузка монстров, боссов, локаций из JSON
"""
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# ═══════════════════════════════════════════════════════════════
# BASE PATHS
# ═══════════════════════════════════════════════════════════════

DATA_DIR = Path(__file__).parent

# ═══════════════════════════════════════════════════════════════
# CONFIG CLASSES
# ═══════════════════════════════════════════════════════════════

@dataclass
class QuestTypeConfig:
    max_active: int              # Максимум активных
    cooldown_minutes: int      # Кулдаун между квестами
    deadline_hours: int | None  # Дедлайн в часах (None = бессрочно)
    can_continue_away: bool   # Можно ли выполнять уйдя с локации


@dataclass
class QuestCategory:
    target_type: str        # monster/boss/xp/location/player
    can_continue_away: bool  # Работает везде или только на месте
    event_name: str         # Имя event для прогресса


# ═══════════════════════════════════════════════════════════════
# GLOBAL QUEST LIMITS
# ═══════════════════════════════════════════════════════════════

BASE_MAX_ACTIVE_QUESTS = 5
MAX_POSSIBLE_ACTIVE_QUESTS = 15
QUEST_COMPLETE_REQUIRED_TO_OFFER = 1  # Нужно выполнить хотя бы 1 перед новыми предложениями
OFFERED_EXPIRE_MINUTES = 10  # Предложенные квесты истекают через 10 минут бездействия

# Slot costs for different quest types
QUEST_SLOT_COSTS = {
    "kill": 1,
    "explore": 1,
    "xp": 1,
    "duel": 1,
    "boss": 1,
    "survive": 1,
    "streak": 1,
    "rare": 1,
}


def get_max_quests_for_player(player_level: int) -> int:
    """Динамический лимит квестов по уровню игрока."""
    return min(BASE_MAX_ACTIVE_QUESTS + player_level // 5, MAX_POSSIBLE_ACTIVE_QUESTS)


def get_max_slots_for_player(player_level: int) -> int:
    """Максимальное количество слотов для квестов."""
    return get_max_quests_for_player(player_level)


def get_slot_cost(quest_type: str) -> int:
    """Возвращает количество слотов, которое занимает квест."""
    return QUEST_SLOT_COSTS.get(quest_type, 1)


# ═══════════════════════════════════════════════════════════════
# QUEST TYPE CONFIG
# ═══════════════════════════════════════════════════════════════

QUEST_TYPE_CONFIG = {
    "kill": QuestTypeConfig(
        max_active=2,
        cooldown_minutes=30,
        deadline_hours=24,
        can_continue_away=True
    ),
    "explore": QuestTypeConfig(
        max_active=2,
        cooldown_minutes=30,
        deadline_hours=None,
        can_continue_away=True
    ),
    "xp": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=30,
        deadline_hours=24,
        can_continue_away=True
    ),
    "duel": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=30,
        deadline_hours=24,
        can_continue_away=True
    ),
    "boss": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=60,
        deadline_hours=48,
        can_continue_away=False
    ),
    "survive": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=0,
        deadline_hours=168,
        can_continue_away=False
    ),
    "streak": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=60,
        deadline_hours=24,
        can_continue_away=True
    ),
    "rare": QuestTypeConfig(
        max_active=1,
        cooldown_minutes=30,
        deadline_hours=48,
        can_continue_away=True
    ),
}


# ═══════════════════════════════════════════════════════════════
# QUEST CATEGORIES
# ═══════════════════════════════════════════════════════════════

QUEST_CATEGORIES = {
    "kill_monster": QuestCategory(
        target_type="monster",
        can_continue_away=True,
        event_name="monster_defeated"
    ),
    "explore_any": QuestCategory(
        target_type="location",
        can_continue_away=True,
        event_name="location_enter"
    ),
    "earn_xp": QuestCategory(
        target_type="xp",
        can_continue_away=True,
        event_name="xp_gained"
    ),
    "win_duel": QuestCategory(
        target_type="player",
        can_continue_away=True,
        event_name="duel_win"
    ),
    "kill_boss": QuestCategory(
        target_type="boss",
        can_continue_away=False,
        event_name="boss_defeated"
    ),
    "survive": QuestCategory(
        target_type="survive",
        can_continue_away=False,
        event_name="battle_won"
    ),
    "win_battle": QuestCategory(
        target_type="streak",
        can_continue_away=True,
        event_name="win_streak"
    ),
    "collect_rare": QuestCategory(
        target_type="rarity",
        can_continue_away=True,
        event_name="rare_drop"
    ),
}


# ═══════════════════════════════════════════════════════════════
# AUTO-LOAD FUNCTIONS
# ═══════════════════════════════════════════════════════════════

def load_bosses() -> list[dict]:
    """Загружает всех боссов из bosses.json"""
    try:
        with open(DATA_DIR / "bosses.json") as f:
            data = json.load(f)
        return data.get("bosses", [])
    except Exception as e:
        print(f"Failed to load bosses: {e}")
        return []


def load_locations() -> list[dict]:
    """Загружает все локации из locations.json"""
    try:
        with open(DATA_DIR / "locations.json") as f:
            data = json.load(f)
        return data.get("locations", [])
    except Exception as e:
        print(f"Failed to load locations: {e}")
        return []


def load_monsters() -> list[dict]:
    """Загружает всех монстров из monsters.json"""
    try:
        with open(DATA_DIR / "monsters.json") as f:
            data = json.load(f)
        # ponytail: файл — голый список, а не {"monsters": [...]}; принимаем оба формата
        return data if isinstance(data, list) else data.get("monsters", [])
    except Exception as e:
        print(f"Failed to load monsters: {e}")
        return []


def load_story_quests() -> list[dict]:
    """Загружает сюжетные квесты из story_quests.json"""
    try:
        with open(DATA_DIR / "story_quests.json") as f:
            data = json.load(f)
        return data.get("story_quests", [])
    except Exception as e:
        print(f"Failed to load story quests: {e}")
        return []


# ═══════════════════════════════════════════════════════════════
# CONVENIENCE FUNCTIONS
# ═══════════════════════════════════════════════════════════════

def get_boss_ids() -> list[str]:
    """Список всех boss_id"""
    return [b["boss_id"] for b in load_bosses() if b.get("boss_id")]


def get_bosses_by_level(min_level: int, max_level: int) -> list[dict]:
    """Боссы по диапазону уровня"""
    return [b for b in load_bosses() 
            if min_level <= b.get("level", 0) <= max_level]


def get_location_ids() -> list[str]:
    """Список всех location_id с quest_enabled"""
    return [loc["id"] for loc in load_locations() 
            if loc.get("quest_enabled", False)]


def get_monster_types() -> list[str]:
    """Список всех типов монстров (использует дефолтные если нет JSON)"""
    monsters = load_monsters()
    if monsters:
        return list(set(m.get("type") for m in monsters if m.get("type")))
    # Дефолтные типы монстров (из factories.py)
    return ["goblin", "rat", "dragon"]


def get_resources() -> list[str]:
    """Список ресурсов из локаций"""
    resources = set()
    for loc in load_locations():
        if res := loc.get("resource"):
            resources.add(res)
    return list(resources)


def get_random_boss(min_level: int = 1, max_level: int = 100) -> dict | None:
    """Случайный босс по уровню"""
    bosses = get_bosses_by_level(min_level, max_level)
    return random.choice(bosses) if bosses else None


def get_random_location(quest_enabled_only: bool = True) -> dict | None:
    """Случайная локация"""
    locs = load_locations()
    if quest_enabled_only:
        locs = [l for l in locs if l.get("quest_enabled", False)]
    return random.choice(locs) if locs else None


def get_random_monster() -> str | None:
    """Случайный тип монстра"""
    monsters = get_monster_types()
    return random.choice(monsters) if monsters else None


# ═══════════════════════════════════════════════════════════════
# REWARD CALCULATIONS
# ═══════════════════════════════════════════════════════════════

def calculate_rewards(quest_type: str, player_level: int) -> tuple[int, int]:
    """Рассчитывает награды с учётом уровня игрока"""
    
    base_rewards = {
        "kill": (200, 15),
        "explore": (150, 10),
        "xp": (250, 10),
        "duel": (300, 25),
        "boss": (500, 40),
        "survive": (400, 30),
        "streak": (300, 20),
        "rare": (350, 25),
    }
    
    base_xp, base_gold = base_rewards.get(quest_type, (100, 2))
    multiplier = 1 + (player_level / 8)  # +12.5% за уровень
    
    xp = int(base_xp * multiplier)
    gold = int(base_gold * multiplier)
    
    return xp, gold


def calculate_penalty(quest_type: str) -> tuple[int, int]:
    """Штраф за проваленный квест (только при timeout)"""
    
    penalties = {
        "kill": (25, 0),
        "explore": (10, 0),
        "xp": (25, 0),
        "duel": (50, 1),
        "boss": (100, 3),
    }
    
    return penalties.get(quest_type, (10, 0))


# ═══════════════════════════════════════════════════════════════
# DEADLINE CALCULATIONS  
# ═══════════════════════════════════════════════════════════════

def calculate_deadline(quest_type: str, player_level: int = 1, target_count: int = 1) -> int | None:
    """Рассчитывает дедлайн от времени ПРИНЯТИЯ квеста"""
    import time
    
    config = QUEST_TYPE_CONFIG.get(quest_type)
    if not config or config.deadline_hours is None:
        return None
    
    hours = config.deadline_hours
    
    if target_count > 10:
        hours += (target_count - 10) * 0.1
    
    return int(time.time()) + int(hours * 3600)


def is_expired(quest) -> bool:
    """Проверка истечения квеста"""
    import time
    if quest.expires_at is None:
        return False
    return time.time() >= quest.expires_at


# ═══════════════════════════════════════════════════════════════
# EVENT TO CATEGORY MAPPING
# ═════════════════════════════════════════════��═��═══════════════

EVENT_TO_CATEGORY = {
    "monster_defeated": "kill_monster",
    "xp_gained": "earn_xp",
    "duel_win": "win_duel",
    "location_enter": "explore_any",
    "boss_defeated": "kill_boss",
    "battle_won": "survive",
    "win_streak": "win_battle",
    "rare_drop": "collect_rare",
}


CATEGORY_TARGET_SOURCE = {
    "kill_monster": get_monster_types,
    "kill_boss": get_boss_ids,
    "explore_any": get_location_ids,
    "earn_xp": lambda: ["xp"],
    "win_duel": lambda: ["player"],
    "survive": lambda: ["survive"],
    "win_battle": lambda: ["streak"],
    "collect_rare": lambda: ["Common", "Uncommon", "Rare", "Epic", "Legendary"],
}


# ═══════════════════════════════════════════════════════════════
# CATEGORY TO TARGET MAPPING
# (первое определение CATEGORY_TARGET_SOURCE - см. выше)
# ═══════════════════════════════════════════════════════════════