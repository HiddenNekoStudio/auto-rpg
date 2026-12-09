"""
game/activity.py — эксклюзивные активности игрока.

Один герой может быть только в ОДНОЙ активной боевой активности
(охота / подземелье / арена). Заявки ставятся атомарным условным
UPDATE: если активность уже занята, заявка проигрывает тихо.

Это закрывает гонку снапшотов (hunting/dungeon/arena тики пишут
hp/mp из разных копий Player) и двойное начисление наград.
"""
import logging

from db import database

logger = logging.getLogger(__name__)

ACTIVITY_HUNT = "hunt"
ACTIVITY_DUNGEON = "dungeon"
ACTIVITY_ARENA = "arena"


async def claim_activity(player, kind: str) -> bool:
    """Атомарно занять активность. False — игрок уже в другой активности."""
    res = await database.fetch_val(
        "UPDATE users SET activity = :a WHERE uid = :uid AND (activity IS NULL OR activity = '') RETURNING 1",
        {"a": kind, "uid": player.uid},
    )
    if not res:
        current = await get_activity_kind(player.uid)
        if current and current != kind:
            logger.info("activity claim denied uid=%s busy_with=%s want=%s",
                        player.uid, current, kind)
    return bool(res)


async def release_activity(player, kind: str) -> None:
    """Отпустить активность (только если она наша — иначе не трогаем)."""
    try:
        await database.execute(
            "UPDATE users SET activity = NULL WHERE uid = :uid AND activity = :a",
            {"a": kind, "uid": player.uid},
        )
    except Exception as e:
        logger.error(f"release_activity error uid={player.uid} kind={kind}: {e}")


async def get_activity_kind(player_uid: int) -> str | None:
    """Текущая активность игрока (None — свободен)."""
    res = await database.fetch_val(
        "SELECT activity FROM users WHERE uid = :uid", {"uid": player_uid})
    return res or None


def has_activity(player) -> bool:
    """Быстрая проверка по in-memory объекту (для циклов и хендлеров)."""
    activity = getattr(player, "activity", None)
    return activity is not None and activity != ""
