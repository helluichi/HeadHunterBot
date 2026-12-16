"""Тесты распознавания команд и их регистрации в MAX."""

from __future__ import annotations

import httpx
import pytest

from bot.config import MaxSettings
from bot.core.router import (
    COMMAND_DESCRIPTIONS,
    Command,
    commands_for_registration,
    detect_command,
    normalize_command_name,
)
from bot.max.client import MaxClient


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # обычные варианты
        ("/help", Command.HELP),
        ("/HELP", Command.HELP),
        ("/Help", Command.HELP),
        ("/help@my_bot", Command.HELP),
        ("/help текст", Command.HELP),
        # пробелы и альтернативные слэши
        ("/ help", Command.HELP),
        ("／help", Command.HELP),  # fullwidth solidus
        ("\\help", Command.HELP),
        # кириллица
        ("/помощь", Command.HELP),
        ("/справка", Command.HELP),
        ("/старт", Command.START),
        ("/источники", Command.SOURCES),
        # остальные команды
        ("/start", Command.START),
        ("/topics", Command.TOPICS),
        ("/темы", Command.TOPICS),
        ("/about", Command.ABOUT),
        ("/reset", Command.RESET),
        ("/clear", Command.RESET),
        ("/sources", Command.SOURCES),
        ("/stats", Command.STATS),
        ("/sync", Command.SYNC),
        # это не команды
        ("help", None),
        ("", None),
        ("   ", None),
        ("/", None),
        ("/неизвестная", None),
        ("Как получить вакансии?", None),
        ("/helpme", None),
    ],
)
def test_detect_command(text: str, expected: Command | None) -> None:
    """Команды распознаются во всех разумных вариантах написания."""
    assert detect_command(text) == expected


def test_normalize_command_name() -> None:
    """Имя команды нормализуется: слэш, регистр, упоминание бота."""
    assert normalize_command_name("/HELP@bot") == "help"
    assert normalize_command_name("/ help") == "help"
    assert normalize_command_name("／сброс") == "сброс"
    assert normalize_command_name("просто текст") is None
    assert normalize_command_name("") is None


def test_commands_for_registration() -> None:
    """Список для PATCH /me/commands корректен по требованиям MAX."""
    commands = commands_for_registration()

    assert len(commands) == len(COMMAND_DESCRIPTIONS) <= 32
    names = {item["name"] for item in commands}
    assert {"start", "help", "about", "reset", "sources"} <= names

    for item in commands:
        assert item["name"].startswith("/") is False, "MAX ожидает имя без слэша"
        assert 1 <= len(item["name"]) <= 64
        assert 1 <= len(item["description"]) <= 128


@pytest.mark.asyncio
async def test_set_commands_sends_patch() -> None:
    """Клиент регистрирует команды методом PATCH /me/commands."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["body"] = request.content.decode()
        return httpx.Response(
            200, json={"commands": [{"name": "help", "description": "Справка"}]}
        )

    settings = MaxSettings(bot_token="t", api_base_url="https://platform-api2.max.ru")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=settings.api_base_url
    ) as http_client:
        client = MaxClient(settings, client=http_client)
        result = await client.set_commands([{"name": "help", "description": "Справка"}])

    assert captured["method"] == "PATCH"
    assert captured["path"] == "/me/commands"
    assert "help" in str(captured["body"])
    assert result == [{"name": "help", "description": "Справка"}]


@pytest.mark.asyncio
async def test_set_commands_skips_empty_list() -> None:
    """Пустой список не отправляется — иначе MAX сотрёт все команды."""

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("Запрос не должен выполняться при пустом списке")

    settings = MaxSettings(bot_token="t", api_base_url="https://platform-api2.max.ru")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=settings.api_base_url
    ) as http_client:
        client = MaxClient(settings, client=http_client)
        assert await client.set_commands([]) == []
