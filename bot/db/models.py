"""ORM-модели базы данных.

Схема покрывает всё, что требует практика: пользователи, их диалоги,
история взаимодействий и метаданные базы знаний.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Базовый декларативный класс всех моделей."""


class MessageRole(str, enum.Enum):
    """Роль автора сообщения."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class SyncStatus(str, enum.Enum):
    """Статус синхронизации базы знаний."""

    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class TimestampMixin:
    """Общие поля времени создания/обновления записи."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class User(Base, TimestampMixin):
    """Пользователь мессенджера MAX."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: ID пользователя в MAX (user_id из Update). Уникален.
    max_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[str | None] = mapped_column(String(255))
    first_name: Mapped[str | None] = mapped_column(String(255))
    last_name: Mapped[str | None] = mapped_column(String(255))
    locale: Mapped[str | None] = mapped_column(String(16))
    is_admin: Mapped[bool] = mapped_column(default=False, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total_requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    dialogs: Mapped[list[Dialog]] = relationship(back_populates="user")

    def __repr__(self) -> str:  # pragma: no cover - отладочное представление
        return f"<User id={self.id} max_user_id={self.max_user_id}>"


class Dialog(Base, TimestampMixin):
    """Диалог (чат) пользователя с ботом."""

    __tablename__ = "dialogs"
    __table_args__ = (UniqueConstraint("max_chat_id", name="uq_dialogs_max_chat_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    max_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_type: Mapped[str] = mapped_column(String(32), default="dialog", nullable=False)
    title: Mapped[str | None] = mapped_column(String(255))
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="dialogs")
    messages: Mapped[list[Message]] = relationship(
        back_populates="dialog", cascade="all, delete-orphan"
    )


class Message(Base):
    """Сообщение диалога: вопрос пользователя или ответ ассистента.

    Таблица — это и есть «история взаимодействий с пользователями».
    """

    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_dialog_created", "dialog_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dialog_id: Mapped[int] = mapped_column(
        ForeignKey("dialogs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    #: Роль хранится строкой (user / assistant / system) — так проще читать SQL.
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: Источники (фрагменты документации), на которые опирался ответ.
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    #: Кто сформировал ответ: yandex | local | system.
    provider: Mapped[str | None] = mapped_column(String(32))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    dialog: Mapped[Dialog] = relationship(back_populates="messages")


class KbDocument(Base, TimestampMixin):
    """Документ базы знаний — один файл документации API HH.ru."""

    __tablename__ = "kb_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Путь в репозитории hhru/api, например docs/vacancies.md.
    path: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(512))
    source_url: Mapped[str | None] = mapped_column(String(1024))
    #: SHA-256 содержимого — чтобы не переиндексировать неизменённые файлы.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: ID файла в Yandex Cloud, если документ загружен в поисковый индекс.
    yandex_file_id: Mapped[str | None] = mapped_column(String(128))

    chunks: Mapped[list[KbChunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class KbChunk(Base):
    """Фрагмент документа — единица поиска в базе знаний."""

    __tablename__ = "kb_chunks"
    __table_args__ = (Index("ix_kb_chunks_document_ordinal", "document_id", "ordinal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Заголовок раздела, к которому относится фрагмент.
    heading: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    document: Mapped[KbDocument] = relationship(back_populates="chunks")


class KbSyncRun(Base):
    """Журнал запусков синхронизации базы знаний."""

    __tablename__ = "kb_sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    status: Mapped[str] = mapped_column(String(16), default=SyncStatus.RUNNING.value, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    documents_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    documents_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunks_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
