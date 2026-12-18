"""One delivery path for direct and broadcast Telegram notifications."""
import asyncio
import logging

from telegram import Bot, Message
from telegram.error import NetworkError, RetryAfter, TimedOut

from core.telegram_utils import retry_after_seconds
from db import database

log = logging.getLogger(__name__)


async def notifications_enabled(uid: int) -> bool:
    row = await database.fetch_one(
        "SELECT notifications_enabled FROM player_preferences WHERE player_uid=:uid", {"uid": uid})
    return bool(row["notifications_enabled"]) if row else True


async def send_to_player(bot: Bot, uid: int, text: str, *, parse_mode: str | None = "HTML",
                         reply_markup=None, check_preferences: bool = True) -> Message | None:
    if check_preferences:
        try:
            if not await notifications_enabled(uid):
                return None
        except Exception:
            log.exception("Could not check notification preference for uid=%s; attempting delivery", uid)
    for attempt in range(3):
        try:
            return await bot.send_message(chat_id=uid, text=text, parse_mode=parse_mode, reply_markup=reply_markup)
        except RetryAfter as exc:
            await asyncio.sleep(retry_after_seconds(exc.retry_after) + 1)
        except (NetworkError, TimedOut):
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
        except Exception:
            log.debug("Notification failed for uid=%s", uid, exc_info=True)
            return None
    return None
