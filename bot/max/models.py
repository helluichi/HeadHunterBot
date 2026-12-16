"""Модели данных MAX Bot API.

Формат объектов описан в документации: https://dev.max.ru/docs-api.
Нам нужны только те поля, которые использует бот, остальное сохраняется
в ``raw`` — так обновления API не ломают приложение.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class UpdateType(StrEnum):
    """Типы событий MAX, которые обрабатывает бот."""

    MESSAGE_CREATED = "message_created"
    MESSAGE_CALLBACK = "message_callback"
    BOT_STARTED = "bot_started"
    BOT_ADDED = "bot_added"
    BOT_REMOVED = "bot_removed"
    BOT_STOPPED = "bot_stopped"
    DIALOG_CLEARED = "dialog_cleared"
    DIALOG_REMOVED = "dialog_removed"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> UpdateType:
        return cls.UNKNOWN


@dataclass(slots=True)
class User:
    """Пользователь MAX (отправитель сообщения)."""

    user_id: int
    name: str | None = None
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    is_bot: bool = False

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> User | None:
        if not payload:
            return None
        user_id = payload.get("user_id")
        if user_id is None:
            return None
        return cls(
            user_id=int(user_id),
            name=payload.get("name"),
            username=payload.get("username"),
            first_name=payload.get("first_name"),
            last_name=payload.get("last_name"),
            is_bot=bool(payload.get("is_bot", False)),
        )

    @property
    def display_name(self) -> str:
        parts = [self.first_name or "", self.last_name or ""]
        name = " ".join(part for part in parts if part).strip()
        return name or self.name or self.username or f"user-{self.user_id}"


@dataclass(slots=True)
class Recipient:
    """Получатель сообщения: диалог, групповой чат или канал."""

    chat_id: int | None = None
    chat_type: str = "dialog"
    user_id: int | None = None

    @property
    def is_dialog(self) -> bool:
        return self.chat_type == "dialog" or self.chat_id is None

    def query_params(self) -> dict[str, int]:
        """Параметры ``POST /messages``: для диалога — user_id, иначе chat_id."""
        if self.is_dialog and self.user_id is not None:
            return {"user_id": self.user_id}
        if self.chat_id is not None:
            return {"chat_id": self.chat_id}
        raise ValueError("Не удалось определить получателя сообщения")


@dataclass(slots=True)
class IncomingMessage:
    """Входящее сообщение пользователя."""

    message_id: str
    text: str
    sender: User
    recipient: Recipient
    timestamp: int = 0
    attachments: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> IncomingMessage | None:
        sender = User.from_payload(payload.get("sender"))
        if sender is None:
            return None

        body = payload.get("body") or {}
        recipient_payload = payload.get("recipient") or {}
        chat_id = recipient_payload.get("chat_id")
        recipient = Recipient(
            chat_id=int(chat_id) if chat_id is not None else None,
            chat_type=str(recipient_payload.get("chat_type") or "dialog"),
            user_id=int(recipient_payload.get("user_id") or sender.user_id),
        )

        text = (body.get("text") or "").strip()
        return cls(
            message_id=str(body.get("mid") or payload.get("mid") or ""),
            text=text,
            sender=sender,
            recipient=recipient,
            timestamp=int(payload.get("timestamp") or 0),
            attachments=list(body.get("attachments") or []),
            raw=payload,
        )


@dataclass(slots=True)
class Callback:
    """Нажатие inline-кнопки."""

    callback_id: str
    payload: str
    user: User | None = None
    message_id: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> Callback | None:
        if not payload:
            return None
        callback_id = payload.get("callback_id")
        if not callback_id:
            return None
        return cls(
            callback_id=str(callback_id),
            payload=str(payload.get("payload") or ""),
            user=User.from_payload(payload.get("user")),
        )


@dataclass(slots=True)
class Update:
    """Одно обновление из long polling или webhook."""

    update_type: UpdateType
    timestamp: int = 0
    message: IncomingMessage | None = None
    callback: Callback | None = None
    user: User | None = None
    chat_id: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_message(self) -> bool:
        return self.update_type is UpdateType.MESSAGE_CREATED and self.message is not None


@dataclass(slots=True)
class BotInfo:
    """Информация о боте (``GET /me``)."""

    user_id: int
    name: str
    username: str | None = None
    is_bot: bool = True


def parse_update(payload: dict[str, Any]) -> Update:
    """Разобрать одно «сырое» обновление MAX."""
    update_type = UpdateType(payload.get("update_type") or "")
    chat_id = payload.get("chat_id")
    update = Update(
        update_type=update_type,
        timestamp=int(payload.get("timestamp") or 0),
        chat_id=int(chat_id) if chat_id is not None else None,
        raw=payload,
    )

    if update_type is UpdateType.MESSAGE_CREATED:
        update.message = IncomingMessage.from_payload(payload.get("message") or {})
        if update.message is not None:
            update.user = update.message.sender
    elif update_type is UpdateType.MESSAGE_CALLBACK:
        update.callback = Callback.from_payload(payload.get("callback"))
        if update.callback is not None:
            update.user = update.callback.user
    else:
        update.user = User.from_payload(payload.get("user"))

    return update


def parse_updates(payloads: list[dict[str, Any]] | None) -> list[Update]:
    """Разобрать пачку обновлений, отбросив некорректные."""
    return [parse_update(item) for item in (payloads or []) if isinstance(item, dict)]
