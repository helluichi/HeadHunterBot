"""Репозитории — весь доступ к БД из других модулей идёт только через них.

Требование практики: «Реализуйте модуль интеграции с БД, описав все функции
для взаимодействия с ней из других модулей». Классы ниже и есть такой контракт:
бизнес-логика не знает ни про SQL, ни про сессии SQLAlchemy.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from bot.db.models import (
    Dialog,
    KbChunk,
    KbDocument,
    KbSyncRun,
    Message,
    MessageRole,
    SyncStatus,
    User,
)

logger = logging.getLogger(__name__)

_WHITESPACE_RE = re.compile(r"\s+", flags=re.UNICODE)


def normalize_text(text: str) -> str:
    """Схлопнуть пробелы и обрезать края."""
    return _WHITESPACE_RE.sub(" ", text).strip()


def sha256_of(text: str) -> str:
    """SHA-256 содержимого — для отслеживания изменений документов."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов (≈4 символа на токен)."""
    return max(1, len(text) // 4)


# ---------------------------------------------------------------------------
# Пользователи
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class UserProfile:
    """Данные пользователя, приходящие из MAX."""

    max_user_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    locale: str | None = None


class UserRepository:
    """Операции с таблицей пользователей."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_max_id(self, max_user_id: int) -> User | None:
        """Найти пользователя по ID в MAX."""
        return self._session.scalar(select(User).where(User.max_user_id == max_user_id))

    def get_or_create(self, profile: UserProfile, *, admin_ids: Sequence[str] = ()) -> User:
        """Найти пользователя или создать нового (upsert по ``max_user_id``)."""
        user = self.get_by_max_id(profile.max_user_id)
        is_admin = str(profile.max_user_id) in {str(item) for item in admin_ids}
        now = datetime.now(UTC)

        if user is None:
            user = User(
                max_user_id=profile.max_user_id,
                username=profile.username,
                first_name=profile.first_name,
                last_name=profile.last_name,
                locale=profile.locale,
                is_admin=is_admin,
                last_seen_at=now,
            )
            self._session.add(user)
            self._session.flush()
            logger.info("Зарегистрирован новый пользователь MAX id=%s", profile.max_user_id)
            return user

        user.username = profile.username or user.username
        user.first_name = profile.first_name or user.first_name
        user.last_name = profile.last_name or user.last_name
        user.locale = profile.locale or user.locale
        user.is_admin = is_admin or user.is_admin
        user.last_seen_at = now
        self._session.flush()
        return user

    def bump_requests(self, user: User, delta: int = 1) -> None:
        """Увеличить счётчик обращений и отметить активность."""
        user.total_requests = (user.total_requests or 0) + delta
        user.last_seen_at = datetime.now(UTC)
        self._session.flush()

    def count(self) -> int:
        """Общее число пользователей."""
        return int(self._session.scalar(select(func.count()).select_from(User)) or 0)

    def top(self, limit: int = 5) -> list[User]:
        """Самые активные пользователи."""
        return list(
            self._session.scalars(select(User).order_by(User.total_requests.desc()).limit(limit))
        )


# ---------------------------------------------------------------------------
# Диалоги и история сообщений
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class HistoryMessage:
    """Реплика диалога в «плоском» виде (для LLM и шаблонов)."""

    role: str
    text: str
    sources: list[dict[str, Any]] | None = None
    created_at: datetime | None = None


class MessageRepository:
    """История взаимодействий: диалоги и сообщения."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # --- Диалоги ---------------------------------------------------------
    def get_or_create_dialog(
        self,
        user: User,
        max_chat_id: int,
        *,
        chat_type: str = "dialog",
        title: str | None = None,
    ) -> Dialog:
        """Найти или создать диалог по ID чата MAX."""
        dialog = self._session.scalar(select(Dialog).where(Dialog.max_chat_id == max_chat_id))
        now = datetime.now(UTC)

        if dialog is None:
            dialog = Dialog(
                max_chat_id=max_chat_id,
                chat_type=chat_type,
                title=title,
                user_id=user.id,
                last_activity_at=now,
            )
            self._session.add(dialog)
            self._session.flush()
            logger.info("Создан диалог chat_id=%s (пользователь %s)", max_chat_id, user.max_user_id)
            return dialog

        dialog.user_id = user.id
        dialog.chat_type = chat_type or dialog.chat_type
        dialog.last_activity_at = now
        if title:
            dialog.title = title
        self._session.flush()
        return dialog

    # --- Сообщения -------------------------------------------------------
    def add_user_message(
        self, dialog: Dialog, text: str, *, max_message_id: str | None = None
    ) -> Message:
        """Сохранить сообщение пользователя."""
        return self._add(dialog, MessageRole.USER.value, text)

    def add_assistant_message(
        self,
        dialog: Dialog,
        text: str,
        *,
        provider: str | None = None,
        latency_ms: int | None = None,
        sources: list[dict[str, Any]] | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        error: str | None = None,
    ) -> Message:
        """Сохранить ответ ассистента с источниками и метриками."""
        return self._add(
            dialog,
            MessageRole.ASSISTANT.value,
            text,
            provider=provider,
            latency_ms=latency_ms,
            sources=sources,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            error=error,
        )

    def _add(
        self,
        dialog: Dialog,
        role: str,
        text: str,
        *,
        provider: str | None = None,
        latency_ms: int | None = None,
        sources: list[dict[str, Any]] | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        error: str | None = None,
    ) -> Message:
        message = Message(
            dialog_id=dialog.id,
            user_id=dialog.user_id,
            role=role,
            text=text,
            provider=provider,
            latency_ms=latency_ms,
            sources=sources,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            error=error,
        )
        self._session.add(message)
        dialog.last_activity_at = datetime.now(UTC)
        self._session.flush()
        return message

    def history(self, dialog: Dialog, limit: int = 10) -> list[HistoryMessage]:
        """Последние ``limit`` сообщений диалога в хронологическом порядке."""
        rows = list(
            self._session.scalars(
                select(Message)
                .where(Message.dialog_id == dialog.id)
                .order_by(Message.id.desc())
                .limit(limit)
            )
        )
        rows.reverse()
        return [
            HistoryMessage(
                role=row.role, text=row.text, sources=row.sources, created_at=row.created_at
            )
            for row in rows
        ]

    def count_for_dialog(self, dialog: Dialog) -> int:
        """Число сообщений в диалоге."""
        return int(
            self._session.scalar(
                select(func.count()).select_from(Message).where(Message.dialog_id == dialog.id)
            )
            or 0
        )

    def total_count(self) -> int:
        """Общее число сообщений в системе."""
        return int(self._session.scalar(select(func.count()).select_from(Message)) or 0)

    def recent(self, limit: int = 10) -> list[Message]:
        """Последние сообщения по всей системе."""
        return list(self._session.scalars(select(Message).order_by(Message.id.desc()).limit(limit)))

    def clear_dialog(self, dialog: Dialog) -> int:
        """Очистить историю диалога; вернуть число удалённых сообщений."""
        result = self._session.execute(delete(Message).where(Message.dialog_id == dialog.id))
        self._session.flush()
        removed = int(result.rowcount or 0)
        logger.info("История диалога %s очищена (%d сообщений)", dialog.max_chat_id, removed)
        return removed


# ---------------------------------------------------------------------------
# База знаний
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class KbChunkData:
    """Фрагмент документа, подготовленный загрузчиком."""

    ordinal: int
    heading: str | None
    content: str

    @property
    def content_hash(self) -> str:
        return sha256_of(self.content)

    @property
    def token_estimate(self) -> int:
        return estimate_tokens(self.content)


@dataclass(slots=True)
class KbDocumentData:
    """Документ документации, подготовленный загрузчиком."""

    path: str
    title: str | None
    source_url: str | None
    content: str
    chunks: list[KbChunkData] = field(default_factory=list)

    @property
    def content_hash(self) -> str:
        return sha256_of(self.content)


class KbRepository:
    """Хранение и выборка базы знаний (документы + фрагменты)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # --- Документы -------------------------------------------------------
    def get_document(self, path: str) -> KbDocument | None:
        """Найти документ по пути в репозитории."""
        return self._session.scalar(
            select(KbDocument)
            .options(selectinload(KbDocument.chunks))
            .where(KbDocument.path == path)
        )

    def upsert_document(self, data: KbDocumentData) -> tuple[KbDocument, bool]:
        """Вставить или обновить документ и его фрагменты.

        :return: (документ, изменился_ли_он). Неизменённые документы
            пропускаются — это ускоряет повторную синхронизацию.
        """
        document = self.get_document(data.path)
        content_hash = data.content_hash

        if document is not None and document.content_hash == content_hash:
            return document, False

        if document is None:
            document = KbDocument(
                path=data.path,
                title=data.title,
                source_url=data.source_url,
                content_hash=content_hash,
                size_bytes=len(data.content.encode("utf-8")),
            )
            self._session.add(document)
            self._session.flush()
        else:
            document.title = data.title
            document.source_url = data.source_url
            document.content_hash = content_hash
            document.size_bytes = len(data.content.encode("utf-8"))
            self._session.execute(delete(KbChunk).where(KbChunk.document_id == document.id))

        for chunk in data.chunks:
            self._session.add(
                KbChunk(
                    document_id=document.id,
                    ordinal=chunk.ordinal,
                    heading=chunk.heading,
                    content=chunk.content,
                    content_hash=chunk.content_hash,
                    token_estimate=chunk.token_estimate,
                )
            )

        self._session.flush()
        return document, True

    def set_yandex_file_id(self, document: KbDocument, file_id: str) -> None:
        """Запомнить ID файла в Yandex Cloud."""
        document.yandex_file_id = file_id
        self._session.flush()

    def delete_missing_documents(self, existing_paths: Iterable[str]) -> int:
        """Удалить документы, которых больше нет в источнике."""
        paths = list(existing_paths)
        stmt = delete(KbDocument)
        if paths:
            stmt = stmt.where(KbDocument.path.notin_(paths))
        result = self._session.execute(stmt)
        self._session.flush()
        return int(result.rowcount or 0)

    # --- Статистика и выборка -------------------------------------------
    def stats(self) -> dict[str, int]:
        """Число документов, фрагментов и символов в базе знаний."""
        documents = int(self._session.scalar(select(func.count()).select_from(KbDocument)) or 0)
        chunks = int(self._session.scalar(select(func.count()).select_from(KbChunk)) or 0)
        chars = int(
            self._session.scalar(select(func.coalesce(func.sum(KbChunk.token_estimate), 0))) or 0
        )
        return {"documents": documents, "chunks": chunks, "tokens": chars}

    def all_chunks(self) -> list[KbChunk]:
        """Все фрагменты с подгруженными документами (для локального поиска)."""
        return list(
            self._session.scalars(
                select(KbChunk)
                .options(selectinload(KbChunk.document))
                .order_by(KbChunk.document_id, KbChunk.ordinal)
            )
        )

    def all_documents(self) -> list[KbDocument]:
        """Все документы базы знаний."""
        return list(self._session.scalars(select(KbDocument).order_by(KbDocument.path)))

    # --- Журнал синхронизаций -------------------------------------------
    def start_sync_run(self) -> KbSyncRun:
        """Открыть запись журнала о начале синхронизации."""
        run = KbSyncRun(status=SyncStatus.RUNNING.value, started_at=datetime.now(UTC))
        self._session.add(run)
        self._session.flush()
        return run

    def finish_sync_run(
        self,
        run: KbSyncRun,
        *,
        status: SyncStatus,
        documents_total: int,
        documents_updated: int,
        chunks_total: int,
        error: str | None = None,
    ) -> KbSyncRun:
        """Закрыть запись журнала синхронизации."""
        run.status = status.value
        run.finished_at = datetime.now(UTC)
        run.documents_total = documents_total
        run.documents_updated = documents_updated
        run.chunks_total = chunks_total
        run.error = error
        self._session.flush()
        return run

    def last_sync_run(self) -> KbSyncRun | None:
        """Последний запуск синхронизации базы знаний."""
        return self._session.scalar(select(KbSyncRun).order_by(KbSyncRun.id.desc()).limit(1))
