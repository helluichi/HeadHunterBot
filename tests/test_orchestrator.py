"""Сквозные тесты общего модуля: команды, провайдеры, резервный поиск."""

from __future__ import annotations

import pytest

from bot.assistant.base import Source
from bot.core.orchestrator import BotService, IncomingContext
from bot.core.router import Command, detect_command
from bot.db.models import KbChunk, KbDocument
from bot.db.session import Database

DOC_TEXT = """# Авторизация

Для доступа к API HH.ru нужен токен приложения или пользователя.

## Заголовок Authorization

Передавайте токен в заголовке: Authorization: Bearer ACCESS_TOKEN.

## Ошибка 403

Если токен просрочен, API возвращает 403 Forbidden."""


def _context(text: str, user_id: int = 1) -> IncomingContext:
    return IncomingContext(chat_id=user_id, user_id=user_id, text=text)


def _seed_kb(database: Database) -> None:
    """Положить один документ в базу знаний (для локального поиска)."""
    with database.session_scope() as session:
        document = KbDocument(
            path="docs/authorization.md",
            title="Авторизация",
            source_url="https://github.com/hhru/api/blob/master/docs/authorization.md",
            content_hash="hash-1",
            size_bytes=len(DOC_TEXT),
        )
        session.add(document)
        session.flush()
        session.add(
            KbChunk(
                document_id=document.id,
                ordinal=0,
                heading="Авторизация",
                content=DOC_TEXT,
                content_hash="chunk-hash-1",
                token_estimate=len(DOC_TEXT) // 4,
            )
        )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/start", Command.START),
        ("/help@hh_bot", Command.HELP),
        ("/RESET", Command.RESET),
        ("/sources теперь", Command.SOURCES),
        ("/статистика", Command.STATS),
        ("Обычный вопрос", None),
        ("", None),
    ],
)
def test_detect_command(text: str, expected: Command | None) -> None:
    """Команды распознаются с учётом регистра, @упоминаний и синонимов."""
    assert detect_command(text) == expected


@pytest.mark.asyncio
async def test_help_command(service: BotService) -> None:
    """Команда /help отвечает справкой без обращения к ассистенту."""
    reply = await service.handle(_context("/help"))

    assert reply.provider == "system"
    assert "Как пользоваться ботом" in reply.text


@pytest.mark.asyncio
async def test_admin_only_command(service: BotService) -> None:
    """Команда /stats доступна только администратору из ADMIN_MAX_USER_IDS."""
    denied = await service.handle(_context("/stats", user_id=2))
    allowed = await service.handle(_context("/stats", user_id=1))

    assert "только администратору" in denied.text
    assert "Статистика бота" in allowed.text


@pytest.mark.asyncio
async def test_empty_message(service: BotService) -> None:
    """Сообщение без текста не роняет бота."""
    reply = await service.handle(_context("   "))
    assert "текстовыми вопросами" in reply.text


@pytest.mark.asyncio
async def test_too_long_question(service: BotService) -> None:
    """Слишком длинный вопрос отклоняется."""
    reply = await service.handle(_context("а" * 2500))
    assert "слишком длинный" in reply.text


@pytest.mark.asyncio
async def test_local_provider_answers_from_kb(service: BotService, database: Database) -> None:
    """Локальный провайдер находит ответ в базе знаний и указывает источник."""
    _seed_kb(database)

    reply = await service.handle(_context("Какой заголовок нужен для авторизации?"))

    assert reply.provider == "local"
    assert "Authorization" in reply.text
    assert reply.sources
    assert reply.sources[0].path == "docs/authorization.md"


@pytest.mark.asyncio
async def test_local_provider_reports_no_answer(service: BotService) -> None:
    """Если в базе знаний пусто, бот честно сообщает об этом."""
    reply = await service.handle(_context("Как настроить вебхуки телеграма?"))

    assert reply.provider == "local"
    assert "не нашёл ответа" in reply.text.lower()


@pytest.mark.asyncio
async def test_conversation_is_saved(service: BotService, database: Database) -> None:
    """История взаимодействий сохраняется в БД."""
    _seed_kb(database)
    await service.handle(_context("Как авторизоваться?"))
    await service.handle(_context("/help"))

    with database.session_scope() as session:
        from sqlalchemy import func, select

        from bot.db.models import Dialog, Message, User

        users = int(session.scalar(select(func.count()).select_from(User)) or 0)
        messages = int(session.scalar(select(func.count()).select_from(Message)) or 0)
        dialogs = int(session.scalar(select(func.count()).select_from(Dialog)) or 0)

    assert users == 1
    assert dialogs == 1
    assert messages >= 3  # вопрос + ответ + команда + ответ на команду


@pytest.mark.asyncio
async def test_reset_clears_history(service: BotService, database: Database) -> None:
    """Команда /reset очищает историю: остаются только сама команда и ответ."""
    _seed_kb(database)
    await service.handle(_context("Как авторизоваться?"))

    reply = await service.handle(_context("/reset"))

    assert "очищена" in reply.text
    with database.session_scope() as session:
        from sqlalchemy import select

        from bot.db.models import Message

        remaining = list(session.scalars(select(Message).order_by(Message.id)))

    # В истории остались только сообщение «/reset» и ответ на него.
    assert [item.role for item in remaining] == ["user", "assistant"]
    assert remaining[0].text == "/reset"


@pytest.mark.asyncio
async def test_sources_command(service: BotService, database: Database) -> None:
    """Команда /sources показывает источники последнего ответа."""
    _seed_kb(database)
    await service.handle(_context("Какой заголовок нужен для авторизации?"))

    reply = await service.handle(_context("/sources"))

    assert "authorization.md" in reply.text or "Авторизация" in reply.text


@pytest.mark.asyncio
async def test_fallback_when_primary_fails(database: Database, settings) -> None:  # type: ignore[no-untyped-def]
    """При сбое основного провайдера используется локальный поиск."""
    from bot.assistant.base import AnswerProvider

    class BrokenProvider(AnswerProvider):  # type: ignore[misc]
        name = "yandex"

        async def answer(self, question, *, history=None):  # type: ignore[no-untyped-def]
            from bot.assistant.yandex import YandexAssistantError

            raise YandexAssistantError("Сервис недоступен")

    _seed_kb(database)
    service = BotService(settings, database, primary=BrokenProvider())  # type: ignore[arg-type]

    reply = await service.handle(_context("Какой заголовок нужен для авторизации?"))

    assert reply.provider == "local"
    assert "Yandex Assistant сейчас недоступен" in reply.text


@pytest.mark.asyncio
async def test_sync_command_uses_handler(database: Database, settings) -> None:  # type: ignore[no-untyped-def]
    """Команда /sync запускает переданный обработчик синхронизации."""

    async def fake_sync() -> str:
        return "База знаний обновлена."

    service = BotService(settings, database, sync_handler=fake_sync)
    reply = await service.handle(_context("/sync", user_id=1))

    assert "обновлена" in reply.text


def test_format_sources_limits_lines() -> None:
    """Блок источников ограничивает число строк."""
    from bot.core.orchestrator import format_sources

    sources = [
        Source(title=f"Раздел {index}", path=f"docs/{index}.md", url=f"https://hh.ru/{index}")
        for index in range(5)
    ]
    block = format_sources(sources)

    assert block.count("\n") == 3  # заголовок + 3 источника
    assert "https://hh.ru/0" in block


def test_answer_sources_roundtrip() -> None:
    """Источники корректно сериализуются в JSON и обратно."""
    source = Source(title="Вакансии", path="docs/vacancies.md", url="https://x", snippet="s")
    restored = Source.from_dict(source.to_dict())

    assert restored == source
