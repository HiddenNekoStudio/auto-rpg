"""
core/shutdown.py — Graceful shutdown для бота
"""
import asyncio
import logging
import signal

logger = logging.getLogger(__name__)


class GracefulShutdown:
    """Обработка корректного завершения работы"""
    
    def __init__(self, app):
        self._app = app
        self._shutdown_started = False
        self._tasks = []
    
    def register(self):
        """Регистрирует signal handlers"""
        loop = asyncio.get_event_loop()
        
        # SIGTERM — docker stop
        loop.add_signal_handler(
            signal.SIGTERM,
            lambda: asyncio.create_task(self._shutdown())
        )
        
        # SIGINT — Ctrl+C
        loop.add_signal_handler(
            signal.SIGINT,
            lambda: asyncio.create_task(self._shutdown())
        )
        
        logger.info("Graceful shutdown registered for SIGTERM/SIGINT")
    
    async def _shutdown(self):
        """Выполняет graceful shutdown"""
        if self._shutdown_started:
            logger.warning("Shutdown already in progress")
            return
            
        self._shutdown_started = True
        logger.info("Starting graceful shutdown...")
        
        try:
            # Stop run_polling through PTB so its updater, application and
            # post_shutdown hook follow the normal lifecycle.
            if self._tasks:
                logger.info(f"Cancelling {len(self._tasks)} tasks...")
                for task in self._tasks:
                    if not task.done():
                        task.cancel()
                # Ждём отмены
                await asyncio.gather(*self._tasks, return_exceptions=True)
            
            logger.info("Requesting Telegram application shutdown...")
            self._app.stop_running()
            
        except Exception as e:
            logger.exception(f"Shutdown error: {e}")
    
    def register_task(self, task):
        """Регистрирует задачу для отмены при shutdown"""
        self._tasks.append(task)
    
    def unregister_task(self, task):
        """Удаляет задачу из списка"""
        if task in self._tasks:
            self._tasks.remove(task)


class HealthChecker:
    """Проверка здоровья бота"""
    
    def __init__(self, app):
        self._app = app
    
    async def check(self) -> bool:
        """Проверяет что бот жив"""
        try:
            bot = self._app.bot
            me = await bot.get_me()
            return me is not None
        except Exception as e:
            logger.error(f"Healthcheck failed: {e}")
            return False
    
    async def monitor(self, interval: int = 60):
        """Мониторинг в фоне"""
        while True:
            try:
                is_alive = await self.check()
                if is_alive:
                    logger.debug("Healthcheck OK")
                else:
                    logger.error("Healthcheck FAILED - bot not responding")
            except Exception as e:
                logger.exception(f"Healthcheck error: {e}")
            
            await asyncio.sleep(interval)
