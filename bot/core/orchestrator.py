"""Общий модуль — «клей», соединяющий БД, ассистента и MAX.

Поток обработки одного сообщения::

    MAX → Router → BotService.handle_text()
        → UserRepository/MessageRepository (PostgreSQL)
        → AnswerProvider (Yandex Assistant или локальный поиск)
        → сохранение ответа и источников (PostgreSQL)
        → Reply → MaxClient (отправка в MAX)
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from bot.assistant.base import Answer, AnswerProvider, Source
from bot.assistant.local import LocalAssistant
from bot.assistant.prompts import (
    ABOUT_TEXT,
    ADMIN_ONLY_TEXT,
    ERROR_TEXT,
    HELP_TEXT,
    SYNC_IN_PROGRESS_TEXT,
    TOO_LONG_TEXT,
    TOPICS_TEXT,
    WELCOME_TEXT,
)
from bot.assistant.yandex import YandexAssistant, YandexAssistantError
from bot.config import Settings
from bot.core.router import Command, Router, detect_command
from bot.db.repository import MessageRepository, UserProfile, UserRepository
from bot.db.session import Database
from bot.max.models import IncomingMessage

logger = logging.getLogger(__name__)

#: Максимальная длина вопроса, который принимает бот.
MAX_QUESTION_LENGTH = 2000

#: Обработчик команды /sync — возвращает текст отчёта.
SyncHandler = Callable[[], Awaitable[str]]


@dataclass(slots=True)
class IncomingContext:
    """Минимальные данные о входящем сообщении, нужные бизнес-логике."""

    chat_id: int
    user_id: int
    text: str
    chat_type: str = "dialog"
    message_id: str = ""
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    locale: str | None = None

    @classmethod
    def from_message(cls, message: IncomingMessage) -> IncomingContext:
        """Построить контекст из разобранного сообщения MAX."""
        recipient = message.recipient
        chat_id = recipient.chat_id or recipient.user_id or message.sender.user_id
        return cls(
            chat_id=int(chat_id),
            user_id=message.sender.user_id,
            text=message.text,
            chat_type=recipient.chat_type,
            message_id=message.message_id,
            username=message.sender.username,
            first_name=message.sender.first_name,
            last_name=message.sender.last_name,
        )


@dataclass(slots=True)
class Reply:
    """Ответ бота, готовый к отправке."""

    text: str
    provider: str = "system"
    sources: list[Source] = field(default_factory=list)
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    #: Inline-клавиатура MAX: список рядов кнопок. Работает независимо от
    #: меню «/», поэтому дублирует основные команды кнопками.
    keyboard: list[list[dict[str, Any]]] | None = None


def build_menu_keyboard() -> list[list[dict[str, Any]]]:
    """Кнопки-команды под ответом (обходят кеш меню «/» в клиенте MAX)."""
    return [
        [{"type": "callback", "text": "Справка", "payload": "/help"}],
        [{"type": "callback", "text": "О чём спросить", "payload": "/topics"}],
        [{"type": "callback", "text": "Источники", "payload": "/sources"}],
        [{"type": "callback", "text": "Очистить историю", "payload": "/reset"}],
    ]


class BotService:
    """Обработка сообщений: команды, вопросы к ассистенту, запись в БД."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        primary: AnswerProvider | None = None,
        fallback: AnswerProvider | None = None,
        sync_handler: SyncHandler | None = None,
    ) -> None:
        self._settings = settings
        self._database = database
        self._router = Router(settings)
        self._fallback = fallback or LocalAssistant(database, top_k=settings.yandex.top_k)
        self._primary = primary or self._build_primary()
        self._sync_handler = sync_handler
        self._sync_running = False

    # ------------------------------------------------------------------
    # Инициализация провайдера
    # ------------------------------------------------------------------
    def _build_primary(self) -> AnswerProvider:
        """Выбрать основной провайдер ответов по настройкам (.env)."""
        yandex = self._settings.yandex
        if yandex.use_local_provider:
            logger.info(
                "Основной провайдер ответов: локальный поиск "
                "(ASSISTANT_PROVIDER=%s, ключи Yandex заданы: %s)",
                yandex.provider,
                yandex.is_configured,
            )
            return self._fallback

        logger.info("Основной провайдер ответов: Yandex Assistant (%s)", yandex.assistant_id)
        return YandexAssistant(yandex)

    @property
    def router(self) -> Router:
        return self._router

    @property
    def providers(self) -> tuple[AnswerProvider, AnswerProvider]:
        return self._primary, self._fallback

    # ------------------------------------------------------------------
    # Обработка сообщения
    # ------------------------------------------------------------------
    async def handle(self, context: IncomingContext) -> Reply:
        """Обработать входящее сообщение и вернуть ответ (без отправки в MAX)."""
        text = (context.text or "").strip()
        command = detect_command(text)

        try:
            return await self._dispatch(context, text, command)
        except Exception:  # noqa: BLE001 - бот не должен падать от одного сообщения
            logger.exception("Ошибка обработки сообщения от %s", context.user_id)
            return Reply(text=ERROR_TEXT, provider="system")

    async def _dispatch(
        self, context: IncomingContext, text: str, command: Command | None
    ) -> Reply:
        if command is not None:
            reply = await self._handle_command(context, command)
            self._persist(context, user_text=text, reply=reply, provider=reply.provider)
            return reply

        if not text:
            return Reply(
                text="Я работаю с текстовыми вопросами по API HH.ru. Напишите вопрос текстом.",
                provider="system",
            )

        if len(text) > MAX_QUESTION_LENGTH:
            return Reply(text=TOO_LONG_TEXT, provider="system")

        return await self._answer_question(context, text)

    async def _answer_question(self, context: IncomingContext, question: str) -> Reply:
        """Основной сценарий: вопрос → ассистент → ответ с источниками."""
        history = self._dialog_history(context)

        started = time.perf_counter()
        answer = await self._ask_provider(question, history)
        latency_ms = answer.latency_ms or int((time.perf_counter() - started) * 1000)

        reply = Reply(
            text=answer.text,
            provider=answer.provider,
            sources=answer.sources,
            latency_ms=latency_ms,
            prompt_tokens=answer.prompt_tokens,
            completion_tokens=answer.completion_tokens,
        )

        sources_block = format_sources(answer.sources)
        if sources_block:
            reply.text = f"{reply.text}\n\n{sources_block}"

        self._persist(context, user_text=question, reply=reply, provider=answer.provider)
        return reply

    async def _ask_provider(self, question: str, history: list[tuple[str, str]]) -> Answer:
        """Спросить основной провайдер; при сбое — резервный локальный поиск."""
        try:
            return await self._primary.answer(question, history=history)
        except YandexAssistantError as exc:
            logger.error("Yandex Assistant недоступен: %s", exc)
        except Exception:  # noqa: BLE001 - любой провайдер может упасть
            logger.exception("Неожиданная ошибка провайдера ответов")

        if not self._settings.yandex.fallback_to_local:
            return Answer(text=ERROR_TEXT, provider="system")

        logger.info("Использую резервный локальный поиск по базе знаний")
        answer = await self._fallback.answer(question, history=history)
        if answer.provider == "local":
            answer.text = (
                "⚠️ Yandex Assistant сейчас недоступен, отвечаю по локальной копии "
                "документации.\n\n" + answer.text
            )
        return answer

    # ------------------------------------------------------------------
    # Команды
    # ------------------------------------------------------------------
    async def _handle_command(self, context: IncomingContext, command: Command) -> Reply:
        """Обработать команду бота (/start, /help, /reset, ...)."""
        if not self._router.allows(command, context.user_id):
            return Reply(text=ADMIN_ONLY_TEXT, provider="system")

        match command:
            case Command.START:
                return Reply(text=WELCOME_TEXT, provider="system", keyboard=build_menu_keyboard())
            case Command.HELP:
                return Reply(text=HELP_TEXT, provider="system", keyboard=build_menu_keyboard())
            case Command.TOPICS:
                return Reply(text=TOPICS_TEXT, provider="system", keyboard=build_menu_keyboard())
            case Command.ABOUT:
                return Reply(text=ABOUT_TEXT, provider="system")
            case Command.RESET:
                removed = self._clear_history(context)
                return Reply(
                    text=f"История диалога очищена (удалено сообщений: {removed}).",
                    provider="system",
                )
            case Command.SOURCES:
                return Reply(text=self._last_sources_text(context), provider="system")
            case Command.STATS:
                return Reply(text=self.stats_text(), provider="system")
            case Command.SYNC:
                return Reply(text=await self._run_sync(), provider="system")

        return Reply(text=HELP_TEXT, provider="system")

    async def _run_sync(self) -> str:
        """Запустить обновление базы знаний по команде администратора."""
        if self._sync_handler is None:
            return "Синхронизация базы знаний не настроена."
        if self._sync_running:
            return SYNC_IN_PROGRESS_TEXT

        self._sync_running = True
        try:
            return await self._sync_handler()
        finally:
            self._sync_running = False

    # ------------------------------------------------------------------
    # Работа с БД
    # ------------------------------------------------------------------
    def _persist(
        self, context: IncomingContext, *, user_text: str, reply: Reply, provider: str
    ) -> None:
        """Сохранить вопрос пользователя и ответ бота в историю."""
        try:
            with self._database.session_scope() as session:
                users = UserRepository(session)
                user = users.get_or_create(
                    UserProfile(
                        max_user_id=context.user_id,
                        username=context.username,
                        first_name=context.first_name,
                        last_name=context.last_name,
                        locale=context.locale,
                    ),
                    admin_ids=self._settings.app.admin_ids,
                )
                dialogs = MessageRepository(session)
                dialog = dialogs.get_or_create_dialog(
                    user, context.chat_id, chat_type=context.chat_type
                )
                if user_text:
                    dialogs.add_user_message(dialog, user_text)
                dialogs.add_assistant_message(
                    dialog,
                    reply.text,
                    provider=provider,
                    latency_ms=reply.latency_ms,
                    sources=[source.to_dict() for source in reply.sources] or None,
                    prompt_tokens=reply.prompt_tokens,
                    completion_tokens=reply.completion_tokens,
                )
                users.bump_requests(user)
        except Exception:  # noqa: BLE001 - сбой БД не должен ломать ответ пользователю
            logger.exception("Не удалось сохранить сообщение в БД")

    def _dialog_history(
        self, context: IncomingContext, limit: int | None = None
    ) -> list[tuple[str, str]]:
        """Последние реплики диалога — контекст для LLM."""
        limit = limit or self._settings.app.history_depth
        try:
            with self._database.session_scope() as session:
                user = UserRepository(session).get_by_max_id(context.user_id)
                if user is None:
                    return []
                dialogs = MessageRepository(session)
                dialog = dialogs.get_or_create_dialog(
                    user, context.chat_id, chat_type=context.chat_type
                )
                return [(item.role, item.text) for item in dialogs.history(dialog, limit=limit)]
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось прочитать историю диалога")
            return []

    def _clear_history(self, context: IncomingContext) -> int:
        """Удалить историю диалога (команда /reset)."""
        try:
            with self._database.session_scope() as session:
                user = UserRepository(session).get_by_max_id(context.user_id)
                if user is None:
                    return 0
                dialogs = MessageRepository(session)
                dialog = dialogs.get_or_create_dialog(
                    user, context.chat_id, chat_type=context.chat_type
                )
                return dialogs.clear_dialog(dialog)
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось очистить историю диалога")
            return 0

    def _last_sources_text(self, context: IncomingContext) -> str:
        """Показать источники последнего ответа (команда /sources)."""
        try:
            with self._database.session_scope() as session:
                user = UserRepository(session).get_by_max_id(context.user_id)
                if user is None:
                    return "Пока нет сохранённых ответов."
                dialogs = MessageRepository(session)
                dialog = dialogs.get_or_create_dialog(
                    user, context.chat_id, chat_type=context.chat_type
                )
                for message in reversed(dialogs.history(dialog, limit=20)):
                    if message.role != "assistant" or not message.sources:
                        continue
                    sources = [Source.from_dict(item) for item in message.sources]
                    return format_sources(
                        sources, header="Источники последнего ответа:"
                    ) or "В последнем ответе источники не указаны."
                return "В последнем ответе источники не указаны."
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось получить источники")
            return "Не удалось получить источники."

    def stats_text(self) -> str:
        """Статистика для администратора (команда /stats)."""
        from sqlalchemy import func, select

        from bot.db.models import KbChunk, KbDocument

        with self._database.session_scope() as session:
            users = UserRepository(session).count()
            messages = MessageRepository(session).total_count()
            documents = int(session.scalar(select(func.count()).select_from(KbDocument)) or 0)
            chunks = int(session.scalar(select(func.count()).select_from(KbChunk)) or 0)

        return "\n".join(
            [
                "📊 Статистика бота",
                f"Пользователей: {users}",
                f"Сообщений в истории: {messages}",
                f"Документов в базе знаний: {documents}",
                f"Фрагментов базы знаний: {chunks}",
                f"Основной провайдер ответов: {self._primary.name}",
                f"Резервный провайдер: {self._fallback.name}",
            ]
        )

    async def close(self) -> None:
        """Освободить ресурсы провайдеров."""
        seen: set[int] = set()
        for provider in (self._primary, self._fallback):
            if id(provider) in seen:
                continue
            seen.add(id(provider))
            close = getattr(provider, "close", None)
            if close is not None:
                await close()


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def format_sources(
    sources: list[Source], *, header: str = "Источники:", limit: int = 3
) -> str:
    """Сформировать блок «Источники» для ответа в MAX."""
    if not sources:
        return ""

    lines = [header]
    for index, source in enumerate(sources[:limit], start=1):
        title = source.title or source.path
        url = source.url or ""
        lines.append(f"{index}. {title} — {url}" if url else f"{index}. {title}")
    return "\n".join(lines)


def build_default_providers(
    settings: Settings, database: Database
) -> tuple[AnswerProvider, AnswerProvider]:
    """Собрать основной и резервный провайдеры ответов."""
    fallback: AnswerProvider = LocalAssistant(database, top_k=settings.yandex.top_k)
    if settings.yandex.use_local_provider:
        return fallback, fallback
    return YandexAssistant(settings.yandex), fallback


__all__ = [
    "BotService",
    "IncomingContext",
    "Reply",
    "build_default_providers",
    "format_sources",
]
