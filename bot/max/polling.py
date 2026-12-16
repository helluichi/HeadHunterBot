"""Long polling MAX — режим разработки и локальной демонстрации.

Документация MAX рекомендует webhook для production, но long polling
удобен для запуска на домашней машине без публичного HTTPS-адреса.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from bot.config import Settings
from bot.core.app import Application
from bot.max.client import MaxApiError

logger = logging.getLogger(__name__)


async def run_polling(settings: Settings, *, application: Application | None = None) -> None:
    """Запустить бота в режиме long polling до остановки по сигналу."""
    app = application or Application(settings)
    app.start()
    stop_event = asyncio.Event()

    def _stop(*_: object) -> None:
        logger.info("Получен сигнал остановки, завершаю работу")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except (NotImplementedError, ValueError):  # pragma: no cover - Windows
            signal.signal(sig, _stop)

    try:
        if not settings.max.dry_run:
            me = await app.max_client.get_me()
            logger.info("Бот запущен: %s (@%s)", me.name, me.username)
            # Регистрируем команды, чтобы они появились в меню «/» MAX.
            await app.register_commands()
        else:
            logger.info("Режим MAX_DRY_RUN: ответы только пишутся в лог")

        if settings.knowledge_base.sync_on_start:
            await app.sync_knowledge_base()

        marker: int | None = None
        logger.info("Long polling запущен")
        while not stop_event.is_set():
            try:
                updates, marker = await app.max_client.get_updates(marker=marker)
            except MaxApiError as exc:
                logger.error("Ошибка получения обновлений: %s", exc)
                await asyncio.sleep(5.0)
                continue

            for update in updates:
                await app.handle_update(update)

            if not updates:
                # Небольшая пауза, если MAX не держит соединение.
                await asyncio.sleep(0.3)
    finally:
        await app.close()


__all__ = ["run_polling"]
