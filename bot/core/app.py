"""Сборка приложения из модулей: БД + MAX + Yandex Assistant + общий модуль."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from bot.assistant.kb import KnowledgeBaseSynchronizer
from bot.config import Settings
from bot.core.orchestrator import BotService, IncomingContext, Reply
from bot.core.router import commands_for_registration
from bot.db.session import Database, init_database
from bot.max.client import MaxApiError, MaxClient
from bot.max.models import IncomingMessage, Recipient, Update, UpdateType

logger = logging.getLogger(__name__)


class Application:
    """Связывает все модули проекта в один работающий механизм."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database: Database = init_database(settings.database)
        self.max_client = MaxClient(settings.max)
        self.synchronizer = KnowledgeBaseSynchronizer(
            self.database, settings.knowledge_base, settings.yandex
        )
        self.service = BotService(
            settings,
            self.database,
            sync_handler=self.sync_knowledge_base,
        )
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------
    # Жизненный цикл
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Отметить старт приложения (лог)."""
        logger.info(
            "Приложение запущено: провайдер=%s, БД=%s",
            self.service.providers[0].name,
            self.database.url,
        )

    async def register_commands(self) -> None:
        """Зарегистрировать команды бота в MAX (меню «/»).

        Без этого команды не отображаются в подсказке MAX, и появляется
        впечатление, что «команды не работают».
        """
        if self.settings.max.dry_run:
            logger.info("MAX_DRY_RUN: регистрация команд пропущена")
            return
        try:
            await self.max_client.set_commands(commands_for_registration())
        except MaxApiError:
            logger.exception("Не удалось зарегистрировать команды бота в MAX")

    async def close(self) -> None:
        """Освободить ресурсы при остановке."""
        for task in list(self._tasks):
            task.cancel()
        await self.max_client.close()
        await self.service.close()
        self.database.dispose()
        logger.info("Приложение остановлено")

    def track_task(self, task: asyncio.Task[Any]) -> None:
        """Учесть фоновую задачу, чтобы не потерять её при остановке."""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------
    # Обработка событий MAX
    # ------------------------------------------------------------------
    async def handle_update(self, update: Update) -> None:
        """Обработать одно событие MAX."""
        try:
            match update.update_type:
                case UpdateType.MESSAGE_CREATED:
                    await self._handle_message(update)
                case UpdateType.BOT_STARTED:
                    await self._handle_bot_started(update)
                case UpdateType.MESSAGE_CALLBACK:
                    await self._handle_callback(update)
                case UpdateType.DIALOG_CLEARED:
                    logger.info("Пользователь очистил историю диалога: %s", update.chat_id)
                case _:
                    logger.debug("Событие %s проигнорировано", update.update_type)
        except Exception:  # noqa: BLE001 - одно событие не должно ронять цикл
            logger.exception("Ошибка обработки события %s", update.update_type)

    async def _handle_message(self, update: Update) -> None:
        message: IncomingMessage | None = update.message
        if message is None or not message.text:
            return

        context = IncomingContext.from_message(message)
        if context.text == "/start" or update.update_type is UpdateType.BOT_STARTED:
            pass  # команда /start обрабатывается общим маршрутизатором

        await self.max_client.send_typing(message.recipient)
        reply = await self.service.handle(context)
        await self._send(message.recipient, reply)

    async def _handle_bot_started(self, update: Update) -> None:
        user = update.user
        if user is None:
            return
        chat_id = update.chat_id or user.user_id
        context = IncomingContext(chat_id=int(chat_id), user_id=user.user_id, text="/start")
        reply = await self.service.handle(context)
        await self._send(Recipient(chat_id=update.chat_id, chat_type="dialog", user_id=user.user_id), reply)

    async def _handle_callback(self, update: Update) -> None:
        callback = update.callback
        if callback is None:
            return

        # Кнопки меню присылают payload вида "/help" — это те же команды,
        # но они работают даже если клиент не показывает меню «/».
        await self.max_client.answer_callback(callback.callback_id)
        if not callback.payload:
            return

        user = callback.user
        message = update.raw.get("message") or {}
        recipient_raw = (message.get("recipient") or {}) if isinstance(message, dict) else {}
        chat_id = recipient_raw.get("chat_id")
        chat_type = str(recipient_raw.get("chat_type") or "dialog")
        user_id = user.user_id if user else recipient_raw.get("user_id")

        if user_id is None:
            logger.warning("Callback без пользователя: %s", callback.callback_id)
            return

        context = IncomingContext(
            chat_id=int(chat_id) if chat_id is not None else int(user_id),
            user_id=int(user_id),
            text=callback.payload,
            chat_type=chat_type,
            username=user.username if user else None,
            first_name=user.first_name if user else None,
            last_name=user.last_name if user else None,
        )
        reply = await self.service.handle(context)
        await self._send(
            Recipient(chat_id=chat_id, chat_type=chat_type, user_id=int(user_id)), reply
        )

    async def _send(self, recipient: Recipient, reply: Reply) -> None:
        """Отправить ответ в MAX или в лог (режим MAX_DRY_RUN)."""
        if self.settings.max.dry_run:
            logger.info("[DRY-RUN] ответ пользователю %s:\n%s", recipient.user_id, reply.text)
            return
        try:
            await self.max_client.send_message(recipient, reply.text, keyboard=reply.keyboard)
        except MaxApiError:
            logger.exception("Не удалось отправить ответ в MAX")

    # ------------------------------------------------------------------
    # База знаний
    # ------------------------------------------------------------------
    async def sync_knowledge_base(self) -> str:
        """Обновить базу знаний (команда /sync и KB_SYNC_ON_START)."""
        logger.info("Запущена синхронизация базы знаний")
        result = await self.synchronizer.sync()
        if result.ok:
            return f"База знаний обновлена.\n{result.as_text()}"
        return f"Синхронизация завершилась с ошибкой.\n{result.as_text()}"


__all__ = ["Application"]
