"""Тесты базы знаний: нарезка markdown и синхронизация из репозитория."""

from __future__ import annotations

import httpx
import pytest

from bot.assistant.kb import (
    DocFile,
    HhDocsLoader,
    KnowledgeBaseSynchronizer,
    build_title,
    split_markdown,
    strip_markdown,
)
from bot.config import KnowledgeBaseSettings, YandexSettings
from bot.db.repository import KbRepository
from bot.db.session import Database

MARKDOWN = """# Вакансии

Раздел описывает работу с вакансиями.

## Поиск вакансий

Метод `GET /vacancies` возвращает список вакансий.

| Параметр | Описание |
|----------|----------|
| text | поисковая строка |

## Получение вакансии

Метод `GET /vacancies/{vacancy_id}` возвращает одну вакансию.

### Требования

Нужен токен приложения.
"""


def test_split_markdown_keeps_headings() -> None:
    """Фрагменты сохраняют заголовки разделов."""
    chunks = split_markdown(MARKDOWN, chunk_size=400, overlap=50, min_chunk_size=10)

    assert chunks
    assert all(chunk.content.strip() for chunk in chunks)
    headings = {chunk.heading for chunk in chunks}
    assert "Вакансии" in headings
    assert "Получение вакансии" in headings


def test_split_markdown_respects_size() -> None:
    """Ни один фрагмент не превышает заданный размер."""
    text = "# Большой раздел\n\n" + ("Абзац текста. " * 500)
    chunks = split_markdown(text, chunk_size=500, overlap=100, min_chunk_size=20)

    assert len(chunks) > 1
    assert all(len(chunk.content) <= 500 for chunk in chunks)


def test_split_markdown_merges_tiny_chunks() -> None:
    """Короткие обрывки приклеиваются к предыдущему фрагменту."""
    text = "# Заголовок\n\nДлинный абзац. " * 20 + "\n\n### Мелкий\n\nok"
    chunks = split_markdown(text, chunk_size=600, overlap=50, min_chunk_size=100)

    assert all(len(chunk.content) >= 1 for chunk in chunks)
    assert all(chunk.ordinal == index for index, chunk in enumerate(chunks))


def test_build_title_and_strip_markdown() -> None:
    """Заголовок берётся из первой строки, разметка удаляется."""
    assert build_title(MARKDOWN, "vacancies") == "Вакансии"
    assert build_title("без заголовка", "vacancies") == "vacancies"
    assert "**жирный**" not in strip_markdown("**жирный** [ссылка](https://hh.ru)")


class _FakeLoader(HhDocsLoader):
    """Загрузчик-заглушка: отдаёт заранее заданные документы."""

    def __init__(self, documents: list[DocFile], settings: KnowledgeBaseSettings) -> None:
        super().__init__(settings)
        self._documents = documents

    async def fetch_documents(self) -> list[DocFile]:  # type: ignore[override]
        return list(self._documents)


@pytest.fixture()
def kb_settings(tmp_path) -> KnowledgeBaseSettings:  # type: ignore[no-untyped-def]
    return KnowledgeBaseSettings(
        repo="hhru/api",
        ref="master",
        local_dir=tmp_path / "docs",
        chunk_size=400,
        chunk_overlap=50,
        min_chunk_size=20,
    )


@pytest.fixture()
def yandex_settings(tmp_path) -> YandexSettings:  # type: ignore[no-untyped-def]
    # Пустые ключи => синхронизация не пытается ходить в Yandex Cloud.
    return YandexSettings(provider="local")


@pytest.mark.asyncio
async def test_synchronizer_saves_documents(
    database: Database, kb_settings: KnowledgeBaseSettings, yandex_settings: YandexSettings
) -> None:
    """Синхронизация сохраняет документы и фрагменты в БД."""
    loader = _FakeLoader(
        [
            DocFile(path="docs/vacancies.md", download_url="", content=MARKDOWN),
            DocFile(path="docs/authorization.md", download_url="", content="# Авторизация\n\nТокен."),
        ],
        kb_settings,
    )
    synchronizer = KnowledgeBaseSynchronizer(database, kb_settings, yandex_settings, loader=loader)

    result = await synchronizer.sync()

    assert result.ok
    assert result.documents_total == 2
    assert result.documents_updated == 2
    assert result.chunks_total > 0

    with database.session_scope() as session:
        repository = KbRepository(session)
        assert repository.stats()["documents"] == 2
        document = repository.get_document("docs/vacancies.md")
        assert document is not None
        assert document.source_url.endswith("docs/vacancies.md")
        assert repository.last_sync_run() is not None


@pytest.mark.asyncio
async def test_synchronizer_is_idempotent(
    database: Database, kb_settings: KnowledgeBaseSettings, yandex_settings: YandexSettings
) -> None:
    """Повторная синхронизация без изменений ничего не переиндексирует."""
    loader = _FakeLoader(
        [DocFile(path="docs/vacancies.md", download_url="", content=MARKDOWN)], kb_settings
    )
    synchronizer = KnowledgeBaseSynchronizer(database, kb_settings, yandex_settings, loader=loader)

    await synchronizer.sync()
    second = await synchronizer.sync()

    assert second.documents_updated == 0
    assert second.chunks_total > 0


@pytest.mark.asyncio
async def test_loader_lists_markdown_only(kb_settings: KnowledgeBaseSettings) -> None:
    """Загрузчик берёт только .md-файлы из папки docs."""
    tree = {
        "tree": [
            {"path": "docs/vacancies.md", "type": "blob", "sha": "1"},
            {"path": "docs/logo.png", "type": "blob", "sha": "2"},
            {"path": "README.md", "type": "blob", "sha": "3"},
            {"path": "docs/payable", "type": "tree", "sha": "4"},
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "raw.githubusercontent.com" in str(request.url):
            return httpx.Response(200, text="# Документ\n\nТекст.")
        return httpx.Response(200, json=tree)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        loader = HhDocsLoader(kb_settings, client=client)
        documents = await loader.fetch_documents()

    assert [doc.path for doc in documents] == ["docs/vacancies.md"]
    assert documents[0].content.startswith("# Документ")
