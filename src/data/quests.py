"""
data/quests.py — система квестов для RPG бота (новая гибкая система)
"""
import random
from datetime import datetime
import uuid as uuid_lib

from data.quest_config import (
    QUEST_TYPE_CONFIG,
    get_random_boss,
    get_random_location,
    get_random_monster,
    calculate_rewards,
    calculate_deadline,
)


QUEST_TYPE_TO_CATEGORY = {
    "kill": "kill_monster",
    "explore": "explore_any",
    "xp": "earn_xp",
    "duel": "win_duel",
    "boss": "kill_boss",
    "survive": "survive",
    "streak": "win_battle",
    "rare": "collect_rare",
}


# Доля квестов на убийство с конкретным видом монстра
KILL_SPECIFIC_CHANCE = 0.5

_RANK_ORDER = ["Common", "Uncommon", "Rare", "Epic", "Legendary"]


def pick_kill_target(player_level: int) -> str | None:
    """id вида монстра для квеста: ранг не выше потолка уровня игрока."""
    import config as cfg
    from game.factories import MonsterFactory

    rank_cap = "Legendary"
    for level, rcap in cfg.LEVEL_RANK_CAP:
        if player_level <= level:
            rank_cap = rcap
            break
    limit = _RANK_ORDER.index(rank_cap)
    pool = [
        m["id"] for m in MonsterFactory.get_config()._data
        if _RANK_ORDER.index(m.get("rank", "Common")) <= limit
    ]
    return random.choice(pool) if pool else None


def monster_label(monster_id: str, lang: str) -> str:
    """Локализованное имя вида по id (или сам id, если не найден)."""
    from game.factories import MonsterFactory

    for m in MonsterFactory.get_config()._data:
        if m["id"] == monster_id:
            return m["name_en"] if lang == "en" else m["name_ru"]
    return monster_id


def generate_quest(
    player,
    quest_type: str,
    location: dict | None,
    lang: str = "ru"
) -> dict:
    config = QUEST_TYPE_CONFIG.get(quest_type)
    if not config:
        return None

    category = QUEST_TYPE_TO_CATEGORY.get(quest_type)
    if not category:
        return None

    if quest_type == "explore":
        target_id = "*"
        target_count = random.randint(3, 10)

    elif quest_type == "kill":
        # Часть квестов целится в конкретный вид (спавн тянется к нему, см. plugins/monsters.py)
        target_id = "*"
        if random.random() < KILL_SPECIFIC_CHANCE:
            target_id = pick_kill_target(player.level) or "*"
        target_count = random.randint(5, 15)

    elif quest_type == "xp":
        target_id = "xp"
        target_count = random.randint(100, 500)

    elif quest_type == "duel":
        target_id = "player"
        target_count = random.randint(1, 3)

    elif quest_type == "boss":
        boss = get_random_boss(min_level=player.level - 10, max_level=player.level + 10)
        target_id = boss.get("boss_id") if boss else None
        target_count = 1

    elif quest_type == "survive":
        target_id = "survive"
        target_count = 1

    elif quest_type == "streak":
        target_id = "streak"
        target_count = random.randint(3, 7)

    elif quest_type == "rare":
        import random as rnd
        target_id = rnd.choice(["Common", "Uncommon", "Rare", "Epic", "Legendary"])
        target_count = random.randint(1, 3)

    else:
        target_id = None
        target_count = 1

    reward_xp, reward_gold = calculate_rewards(quest_type, player.level)

    quest_key = str(uuid_lib.uuid4())

    title, description = generate_quest_text(category, target_id, target_count, location, lang)

    return {
        "quest_key": quest_key,
        "quest_type": quest_type,
        "category": category,
        "title": title,
        "description": description,
        "location_id": location.get("id") if location else "",
        "target_type": category.split("_")[0],
        "target_id": target_id,
        "target_count": target_count,
        "progress": 0,
        "reward_xp": reward_xp,
        "reward_gold": reward_gold,
        "reward_item": "",
        "status": "offered",
        "expires_at": calculate_deadline(quest_type, player.level, target_count),
        "created_at": int(datetime.now().timestamp()),
    }


def generate_quest_text(category: str, target_id: str, target_count: int, location: dict | None, lang: str) -> tuple[str, str]:
    loc_name = location.get(f"name_{lang}", location.get("name_en", "")) if location else ""

    templates_ru = {
        "kill_monster": (f"Убить {target_count} монстров", "Побеждай монстров в любых локациях"),
        "explore_any": (f"Исследовать {target_count} локаций", "Посети любые локации"),
        "earn_xp": (f"Набрать {target_count} XP", "Получай опыт в любых действиях"),
        "win_duel": (f"Победить {target_count}x в дуэли", "Выиграй дуэль у игрока"),
        "kill_boss": ("Победить босса", "Одолей босса"),
        "survive": ("Выжить в бою", "Не проиграй ни одного боя"),
        "win_battle": (f"Победить {target_count}x подряд", "Одержи победы без поражений"),
        "collect_rare": (f"Получить {target_count}x {target_id}", f"Добудь предмет уровня {target_id}"),
    }

    templates_en = {
        "kill_monster": (f"Kill {target_count} monsters", "Defeat monsters in any location"),
        "explore_any": (f"Explore {target_count} locations", "Visit any locations"),
        "earn_xp": (f"Earn {target_count} XP", "Earn experience in any activity"),
        "win_duel": (f"Win {target_count}x duels", "Win a duel against a player"),
        "kill_boss": ("Defeat a boss", "Defeat the boss"),
        "survive": ("Survive a battle", "Don't lose any battle"),
        "win_battle": (f"Win {target_count}x in a row", "Win battles without defeats"),
        "collect_rare": (f"Get {target_count}x {target_id}", f"Obtain a {target_id} item"),
    }

    templates = templates_ru if lang == "ru" else templates_en

    if category == "kill_monster" and target_id not in ("*", "", None):
        label = monster_label(target_id, lang)
        if lang == "ru":
            return (f"Убить {target_count}x: {label}", f"Победи {label} {target_count} раз")
        return (f"Kill {target_count}x {label}", f"Defeat {label} {target_count} times")

    return templates.get(category, ("Unknown quest", "Complete the quest"))
