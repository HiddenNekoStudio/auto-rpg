"""
game/activity.py — эксклюзивные активности игрока.

Один герой может быть только в ОДНОЙ активной боевой активности
(охота / подземелье / арена). Заявки ставятся атомарным условным
UPDATE: если активность уже занята, заявка проигрывает тихо.

Это закрывает гонку снапшотов (hunting/dungeon/arena тики пишут
hp/mp из разных копий Player) и двойное начисление наград.
"""
import logging
import time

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
            "UPDATE users SET activity = '' WHERE uid = :uid AND activity = :a",
            {"a": kind, "uid": player.uid},
        )
    except Exception as e:
        logger.error(f"release_activity error uid={player.uid} kind={kind}: {e}")


async def reconcile_stale_activities() -> None:
    """Clear activity markers whose corresponding run no longer exists.

    The marker and run are written separately.  A process crash or an old
    deployment may therefore leave a player permanently marked as busy.  This
    startup repair only removes a marker when its active run is absent, so it
    never interrupts a valid arena or dungeon run.
    """
    now = int(time.time())
    repairs = (
        (
            ACTIVITY_ARENA,
            "UPDATE users SET activity = '' WHERE activity = 'arena' "
            "AND NOT EXISTS (SELECT 1 FROM arena_runs "
            "WHERE arena_runs.player_uid = users.uid AND arena_runs.status = 'active')",
        ),
        (
            ACTIVITY_DUNGEON,
            "UPDATE users SET activity = '' WHERE activity = 'dungeon' "
            "AND NOT EXISTS (SELECT 1 FROM dungeon_runs "
            "WHERE dungeon_runs.player_uid = users.uid AND dungeon_runs.status = 'active')",
        ),
        (
            ACTIVITY_HUNT,
            "UPDATE users SET activity = '' WHERE activity = 'hunt' "
            "AND (hunting_expires_at IS NULL OR hunting_expires_at <= :now)",
        ),
    )
    for kind, query in repairs:
        await database.execute(query, {"now": now})
        logger.info("reconciled stale %s activity markers", kind)


async def get_activity_kind(player_uid: int) -> str | None:
    """Текущая активность игрока (None — свободен)."""
    res = await database.fetch_val(
        "SELECT activity FROM users WHERE uid = :uid", {"uid": player_uid})
    return res or None


def has_activity(player) -> bool:
    """Быстрая проверка по in-memory объекту (для циклов и хендлеров)."""
    activity = getattr(player, "activity", None)
    return activity is not None and activity != ""
