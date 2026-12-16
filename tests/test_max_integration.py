"""Тесты модуля интеграции с MAX: разбор событий и HTTP-клиент."""

from __future__ import annotations

import httpx
import pytest

from bot.config import MaxSettings
from bot.max.client import MaxApiError, MaxClient, split_message
from bot.max.models import UpdateType, parse_update

MESSAGE_UPDATE = {
    "update_type": "message_created",
    "timestamp": 1700000000000,
    "message": {
        "sender": {
            "user_id": 777,
            "first_name": "Иван",
            "last_name": "Петров",
            "username": "ivan",
            "is_bot": False,
        },
        "recipient": {"chat_id": 888, "chat_type": "dialog", "user_id": 777},
        "timestamp": 1700000000000,
        "body": {"mid": "mid.123", "seq": 1, "text": "Как получить вакансии?"},
    },
}


def test_parse_message_update() -> None:
    """Событие message_created разбирается в IncomingMessage."""
    update = parse_update(MESSAGE_UPDATE)

    assert update.update_type is UpdateType.MESSAGE_CREATED
    assert update.message is not None
    assert update.message.text == "Как получить вакансии?"
    assert update.message.sender.user_id == 777
    assert update.message.recipient.chat_id == 888
    assert update.message.recipient.query_params() == {"user_id": 777}


def test_parse_bot_started() -> None:
    """Событие bot_started даёт пользователя без сообщения."""
    update = parse_update(
        {
            "update_type": "bot_started",
            "timestamp": 1,
            "chat_id": 42,
            "user": {"user_id": 42, "first_name": "Анна"},
        }
    )

    assert update.update_type is UpdateType.BOT_STARTED
    assert update.user is not None
    assert update.user.first_name == "Анна"


def test_parse_unknown_update_is_safe() -> None:
    """Неизвестные события не ломают разбор."""
    update = parse_update({"update_type": "something_new", "timestamp": 1})
    assert update.update_type is UpdateType.UNKNOWN


def test_parse_message_without_sender() -> None:
    """Сообщение без отправителя отбрасывается."""
    update = parse_update(
        {"update_type": "message_created", "message": {"recipient": {"chat_id": 1}}}
    )
    assert update.message is None


def test_split_message_by_paragraphs() -> None:
    """Длинный текст делится по абзацам, лимит не превышается."""
    text = "\n\n".join(f"Абзац номер {index} " + "слово " * 40 for index in range(20))
    parts = split_message(text, limit=500)

    assert len(parts) > 1
    assert all(len(part) <= 500 for part in parts)
    assert "".join(parts).replace("\n", " ").split()[0] == "Абзац"


def test_split_message_short_text() -> None:
    """Короткий текст не делится."""
    assert split_message("Привет", limit=100) == ["Привет"]
    assert split_message("", limit=100) == [""]


@pytest.mark.asyncio
async def test_client_sends_message_with_auth_header() -> None:
    """Клиент отправляет Authorization без префикса Bearer и user_id в query."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"message": {"body": {"mid": "1"}}})

    settings = MaxSettings(bot_token="secret-token", api_base_url="https://platform-api2.max.ru")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=settings.api_base_url
    ) as http_client:
        client = MaxClient(settings, client=http_client)
        from bot.max.models import Recipient

        ok = await client.send_message(Recipient(user_id=777), "Ответ")

    assert ok is True
    assert captured["auth"] == "secret-token"
    assert "user_id=777" in str(captured["url"])
    assert "Ответ" in str(captured["body"])


@pytest.mark.asyncio
async def test_client_raises_on_api_error() -> None:
    """Ошибка API превращается в MaxApiError с кодом."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"code": "chat.denied", "message": "Запрещено"})

    settings = MaxSettings(bot_token="t", api_base_url="https://platform-api2.max.ru")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=settings.api_base_url
    ) as http_client:
        client = MaxClient(settings, client=http_client)
        with pytest.raises(MaxApiError) as error:
            await client.get_me()

    assert error.value.status_code == 403
    assert error.value.code == "chat.denied"


@pytest.mark.asyncio
async def test_client_long_polling_returns_marker() -> None:
    """Long polling возвращает обновления и следующую метку."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/updates" in str(request.url)
        return httpx.Response(200, json={"updates": [MESSAGE_UPDATE], "marker": 12345})

    settings = MaxSettings(bot_token="t", api_base_url="https://platform-api2.max.ru", poll_timeout=1)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=settings.api_base_url
    ) as http_client:
        client = MaxClient(settings, client=http_client)
        updates, marker = await client.get_updates()

    assert marker == 12345
    assert len(updates) == 1
    assert updates[0].message is not None
