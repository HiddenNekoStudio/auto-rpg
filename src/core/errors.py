"""
core/errors.py — Глобальный обработчик ошибок
"""
import logging

from telegram import Update
from telegram.ext import ContextTypes

from core.exceptions import (
    AdminOnly,
    DatabaseError,
    InsufficientTokens,
    LevelTooLow,
    PlayerNotFound,
    QuestAlreadyActive,
    QuestNotFound,
    RaceNotSelected,
)

logger = logging.getLogger(__name__)


async def global_error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Глобальный обработчик ошибок — бот не падает при багах"""

    # Логируем реальную ошибку (с трейсбеком) ДО проверки update.
    # Раньше при update=None мы просто возвращались и теряли причину —
    # в логе оставался только бесполезный "Update is None".
    if context.error is not None:
        logger.error(
            f"Unhandled error (update={type(update).__name__}): {context.error}",
            exc_info=context.error,
        )
        try:
            from services.community_features import audit
            uid = update.effective_user.id if update and update.effective_user else 0
            await audit(uid, uid, "application_error", {
                "error_type": type(context.error).__name__,
                "update_type": type(update).__name__ if update else "none",
            })
        except Exception:
            logger.debug("Could not persist application error in audit log", exc_info=True)

    if not update:
        # Ошибка вне контекста запроса (старт/фоновые задачи) — ответить некому.
        logger.warning("Error with no active Update; see traceback above")
        return
    
    # Получаем язык игрока для ответа
    lang = "ru"
    try:
        from db import Player
        if update.effective_user:
            player = await Player.objects.get_or_none(uid=update.effective_user.id)
            if player and player.lang:
                lang = player.lang
    except Exception:
        pass
    
    if not update.callback_query and not update.message and not update.effective_user:
        logger.warning("Unknown update type in error handler")
        return
    
    try:
        # Пытаемся получить original error из context
        error = context.error
        if not error:
            logger.warning("No error in context")
            return
            
        # Логируем ошибку
        logger.exception(
            f"Unhandled error: {type(error).__name__}: {error}"
        )
        
        # Определяем тип ошибки и ответ
        if isinstance(error, PlayerNotFound):
            reply = error.reply(lang)
        elif isinstance(error, InsufficientTokens):
            reply = error.reply(lang)
        elif isinstance(error, LevelTooLow):
            reply = error.reply(lang)
        elif isinstance(error, AdminOnly):
            reply = error.reply(lang)
        elif isinstance(error, RaceNotSelected):
            reply = error.reply(lang)
        elif isinstance(error, QuestAlreadyActive):
            reply = error.reply(lang)
        elif isinstance(error, QuestNotFound):
            reply = error.reply(lang)
        elif isinstance(error, DatabaseError):
            reply = error.reply(lang)
        else:
            # Неизвестная ошибка — generic ответ
            if lang == "en":
                reply = "An error occurred. Please try again later."
            else:
                reply = "Произошла ошибка. Попробуй позже."
        
        # Отправляем ответ пользователю
        if update.callback_query:
            try:
                await update.callback_query.answer(reply, show_alert=True)
            except Exception:
                pass
        elif update.message:
            try:
                await update.message.reply_text(reply)
            except Exception:
                pass
                
    except Exception as e:
        # Даже в error handler может быть ошибка
        logger.exception(f"Error in error handler: {e}")


# Функция для создания контекстного менеджера error handling
def create_error_wrapper(handler_name: str):
    """Декоратор для оборачивания хендлеров с логированием"""
    def decorator(func):
        async def wrapper(update, context):
            try:
                return await func(update, context)
            except Exception as e:
                logger.exception(f"Error in {handler_name}: {e}")
                # Пробрасываем — global_error_handler поймает
                raise
        return wrapper
    return decorator
