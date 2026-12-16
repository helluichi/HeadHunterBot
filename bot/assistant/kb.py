"""Загрузка документации API HH.ru и синхронизация базы знаний.

Модуль обеспечивает требование «обновление базы знаний — должно
автоматически подтягивать в ассистента базу знаний»:

1. скачивает markdown-файлы из папки ``docs`` репозитория ``hhru/api``;
2. режет их на фрагменты по разделам (заголовкам) с перекрытием;
3. сохраняет фрагменты в PostgreSQL (для локального поиска и истории);
4. выгружает изменённые документы в поисковый индекс Yandex Cloud (RAG).
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from bot.assistant.base import Source
from bot.config import KnowledgeBaseSettings, YandexSettings
from bot.db.models import SyncStatus
from bot.db.repository import KbChunkData, KbDocumentData, KbRepository
from bot.db.session import Database

logger = logging.getLogger(__name__)

_GITHUB_API = "https://api.github.com"
_RAW_GITHUB = "https://raw.githubusercontent.com"

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"^#{1,3}\s+\S")


# ---------------------------------------------------------------------------
# Модели данных
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class DocFile:
    """Документ документации, полученный из репозитория."""

    path: str
    download_url: str
    content: str
    sha: str | None = None

    @property
    def name(self) -> str:
        """Имя документа без расширения (используется как имя файла в Cloud)."""
        return Path(self.path).stem


@dataclass(slots=True)
class KnowledgeBaseSyncResult:
    """Итоги одной синхронизации базы знаний."""

    documents_total: int = 0
    documents_updated: int = 0
    chunks_total: int = 0
    removed_documents: int = 0
    indexed_in_yandex: int = 0
    error: str | None = None
    duration_sec: float = 0.0
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_text(self) -> str:
        """Короткий отчёт для команды /sync и логов."""
        lines = [
            f"Документов обработано: {self.documents_total}",
            f"Обновлено/добавлено: {self.documents_updated}",
            f"Фрагментов: {self.chunks_total}",
        ]
        if self.removed_documents:
            lines.append(f"Удалено устаревших: {self.removed_documents}")
        if self.indexed_in_yandex:
            lines.append(f"Выгружено в Yandex Cloud: {self.indexed_in_yandex}")
        if self.error:
            lines.append(f"Ошибка: {self.error}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Нарезка markdown на фрагменты
# ---------------------------------------------------------------------------
def split_markdown(
    text: str,
    *,
    chunk_size: int = 1500,
    overlap: int = 200,
    min_chunk_size: int = 120,
) -> list[KbChunkData]:
    """Разрезать markdown на фрагменты по заголовкам и размеру.

    1. Документ делится на секции по заголовкам ``#``/``##``/``###``.
    2. Большие секции дробятся по абзацам, длинные абзацы — по символам.
    3. Слишком короткие «огрызки» приклеиваются к предыдущему фрагменту.

    :return: список фрагментов с номерами и заголовками разделов.
    """
    chunk_size = max(200, chunk_size)
    overlap = max(0, min(overlap, chunk_size // 2))
    min_chunk_size = max(0, min_chunk_size)

    chunks: list[KbChunkData] = []
    for heading, body in _split_sections(text):
        for piece in _split_by_size(body, chunk_size, overlap):
            piece = piece.strip()
            if piece:
                chunks.append(KbChunkData(ordinal=len(chunks), heading=heading or None, content=piece))

    merged: list[KbChunkData] = []
    for chunk in chunks:
        can_merge = (
            merged
            and len(chunk.content) < min_chunk_size
            and len(merged[-1].content) + len(chunk.content) <= chunk_size
        )
        if can_merge:
            previous = merged[-1]
            merged[-1] = KbChunkData(
                ordinal=previous.ordinal,
                heading=previous.heading,
                content=f"{previous.content}\n\n{chunk.content}".strip(),
            )
        else:
            merged.append(chunk)

    return [
        KbChunkData(ordinal=index, heading=chunk.heading, content=chunk.content)
        for index, chunk in enumerate(merged)
    ]


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Разделить markdown на секции по заголовкам."""
    sections: list[tuple[str, list[str]]] = []
    heading = ""
    body: list[str] = []

    for line in text.splitlines():
        if _HEADING_RE.match(line):
            if body:
                sections.append((heading, body))
            heading = line.lstrip("#").strip()
            body = []
        else:
            body.append(line)

    if body:
        sections.append((heading, body))

    result = [(title, "\n".join(lines)) for title, lines in sections]
    return [(title, content) for title, content in result if content.strip()]


def _split_by_size(body: str, chunk_size: int, overlap: int) -> list[str]:
    """Разбить текст секции на части не длиннее ``chunk_size``."""
    body = body.strip()
    if not body:
        return []
    if len(body) <= chunk_size:
        return [body]

    pieces: list[str] = []
    buffer = ""

    for paragraph in (part for part in re.split(r"\n\s*\n", body) if part.strip()):
        if len(paragraph) > chunk_size:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.extend(_hard_split(paragraph, chunk_size, overlap))
            continue

        candidate = f"{buffer}\n\n{paragraph}" if buffer else paragraph
        if len(candidate) <= chunk_size:
            buffer = candidate
        else:
            if buffer:
                pieces.append(buffer)
            buffer = paragraph

    if buffer:
        pieces.append(buffer)
    return pieces


def _hard_split(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Разрезать длинный текст (например, таблицу) на куски с перекрытием."""
    step = max(1, chunk_size - overlap)
    return [text[index : index + chunk_size] for index in range(0, len(text), step)]


def build_title(text: str, default: str) -> str:
    """Взять первый заголовок документа как название, иначе — имя файла."""
    for line in text.splitlines():
        match = re.match(r"^#\s+(.+)$", line.strip())
        if match:
            return match.group(1).strip()
    return default


def strip_markdown(text: str) -> str:
    """Убрать markdown-разметку — для коротких сниппетов источников."""
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _HTML_TAG_RE.sub("", text)
    text = re.sub(r"[*_`>#~]", "", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Загрузчик документации
# ---------------------------------------------------------------------------
class HhDocsLoader:
    """Скачивает документацию из репозитория hhru/api через GitHub API."""

    def __init__(self, settings: KnowledgeBaseSettings, *, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client

    async def fetch_documents(self) -> list[DocFile]:
        """Получить все markdown-файлы из папки ``docs`` репозитория."""
        if self._client is not None:
            return await self._fetch_with(self._client)

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._settings.request_timeout, connect=15.0),
            headers={"User-Agent": "hh-assistant-bot/1.0", "Accept": "application/vnd.github+json"},
            follow_redirects=True,
        ) as client:
            return await self._fetch_with(client)

    async def _fetch_with(self, client: httpx.AsyncClient) -> list[DocFile]:
        files = await self._list_markdown_files(client)
        if self._settings.max_docs:
            files = files[: self._settings.max_docs]
        logger.info("Будет загружено markdown-файлов: %d", len(files))

        semaphore = asyncio.Semaphore(max(1, self._settings.concurrency))

        async def load(item: dict[str, Any]) -> DocFile | None:
            async with semaphore:
                return await self._download(client, item)

        results = await asyncio.gather(*(load(item) for item in files), return_exceptions=True)

        documents: list[DocFile] = []
        for result in results:
            if isinstance(result, BaseException):
                logger.warning("Не удалось загрузить документ: %s", result)
            elif result is not None:
                documents.append(result)

        # Локальные дополнения к базе знаний (см. data/kb_extra/README.md):
        # в hhru/api часть методов описана только ссылкой на OpenAPI.
        documents.extend(self._load_local_extras())

        documents.sort(key=lambda doc: doc.path)
        logger.info("Загружено документов: %d", len(documents))
        return documents

    def _load_local_extras(self) -> list[DocFile]:
        """Прочитать markdown-файлы из ``data/kb_extra`` (если папка есть)."""
        extras_dir = self._settings.local_dir.parent / "kb_extra"
        if not extras_dir.exists():
            return []

        extras: list[DocFile] = []
        for path in sorted(extras_dir.glob("*.md")):
            try:
                content = path.read_text(encoding="utf-8")
            except OSError:
                logger.warning("Не удалось прочитать %s", path, exc_info=True)
                continue
            if not content.strip():
                continue
            extras.append(
                DocFile(
                    path=f"docs/{path.name}",
                    download_url="",
                    content=content,
                )
            )
        if extras:
            logger.info("Добавлены локальные дополнения к базе знаний: %d", len(extras))
        return extras

    async def _list_markdown_files(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        """Обойти дерево репозитория и оставить только ``.md`` из папки docs."""
        url = f"{_GITHUB_API}/repos/{self._settings.repo}/git/trees/{self._settings.ref}"
        response = await client.get(url, params={"recursive": "1"})
        response.raise_for_status()

        tree = response.json().get("tree") or []
        prefix = self._settings.docs_path.strip("/") + "/"
        return [
            item
            for item in tree
            if item.get("type") == "blob"
            and str(item.get("path", "")).startswith(prefix)
            and str(item.get("path", "")).endswith((".md", ".markdown"))
        ]

    async def _download(self, client: httpx.AsyncClient, item: dict[str, Any]) -> DocFile | None:
        path = str(item["path"])
        url = f"{_RAW_GITHUB}/{self._settings.repo}/{self._settings.ref}/{path}"
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("Ошибка скачивания %s: %s", path, exc)
            return None

        content = response.text
        if not content.strip():
            return None

        return DocFile(path=path, download_url=url, content=content, sha=str(item.get("sha") or ""))


# ---------------------------------------------------------------------------
# Синхронизация базы знаний
# ---------------------------------------------------------------------------
class KnowledgeBaseSynchronizer:
    """Документация → PostgreSQL → поисковый индекс Yandex Cloud."""

    def __init__(
        self,
        database: Database,
        kb_settings: KnowledgeBaseSettings,
        yandex_settings: YandexSettings,
        *,
        loader: HhDocsLoader | None = None,
        yandex_client: Any | None = None,
    ) -> None:
        self._database = database
        self._kb = kb_settings
        self._yandex = yandex_settings
        self._loader = loader or HhDocsLoader(kb_settings)
        self._yandex_client = yandex_client

    async def sync(self, *, upload_to_yandex: bool | None = None) -> KnowledgeBaseSyncResult:
        """Выполнить синхронизацию базы знаний.

        :param upload_to_yandex: выгружать ли документы в Yandex Cloud.
            По умолчанию — да, если в ``.env`` заданы ключи.
        """
        started = asyncio.get_running_loop().time()
        result = KnowledgeBaseSyncResult()
        run_id = self._start_run()

        try:
            documents = await self._loader.fetch_documents()
            result.documents_total = len(documents)
            result.chunks_total = self._save_documents(documents, result)
            result.stats = self._stats()

            should_upload = (
                upload_to_yandex if upload_to_yandex is not None else self._yandex.is_configured
            )
            if should_upload and documents:
                result.indexed_in_yandex = await self._upload_to_yandex(documents)
        except Exception as exc:  # noqa: BLE001 - отчёт должен сохраниться в любом случае
            logger.exception("Синхронизация базы знаний завершилась ошибкой")
            result.error = str(exc)
            self._finish_run(run_id, result, status=SyncStatus.FAILED)
        else:
            self._finish_run(run_id, result, status=SyncStatus.SUCCESS)
        finally:
            result.duration_sec = asyncio.get_running_loop().time() - started

        logger.info(
            "Синхронизация БЗ: документов=%d, обновлено=%d, фрагментов=%d, за %.1f c",
            result.documents_total,
            result.documents_updated,
            result.chunks_total,
            result.duration_sec,
        )
        return result

    # ------------------------------------------------------------------
    def _save_documents(self, documents: list[DocFile], result: KnowledgeBaseSyncResult) -> int:
        """Сохранить документы и фрагменты в БД. Возвращает число фрагментов."""
        chunks_total = 0
        with self._database.session_scope() as session:
            repository = KbRepository(session)
            for document in documents:
                chunks = split_markdown(
                    document.content,
                    chunk_size=self._kb.chunk_size,
                    overlap=self._kb.chunk_overlap,
                    min_chunk_size=self._kb.min_chunk_size,
                )
                data = KbDocumentData(
                    path=document.path,
                    title=build_title(document.content, Path(document.path).stem),
                    source_url=(
                        f"https://github.com/{self._kb.repo}/blob/{self._kb.ref}/{document.path}"
                    ),
                    content=document.content,
                    chunks=chunks,
                )
                _, updated = repository.upsert_document(data)
                if updated:
                    result.documents_updated += 1
                chunks_total += len(chunks)

            result.removed_documents = repository.delete_missing_documents(
                doc.path for doc in documents
            )
        return chunks_total

    async def _upload_to_yandex(self, documents: list[DocFile]) -> int:
        """Выгрузить изменённые документы в поисковый индекс Yandex Cloud."""
        if self._yandex_client is None:
            from bot.assistant.yandex import YandexAssistant

            self._yandex_client = YandexAssistant(self._yandex)

        uploaded = 0
        for document in documents:
            try:
                await self._yandex_client.upload_document(
                    name=document.path, content=document.content
                )
                uploaded += 1
            except Exception:  # noqa: BLE001 - один файл не должен ломать синхронизацию
                logger.exception("Не удалось выгрузить %s в Yandex Cloud", document.path)

        if uploaded:
            await self._yandex_client.rebuild_index()
        return uploaded

    def _stats(self) -> dict[str, int]:
        with self._database.session_scope() as session:
            return KbRepository(session).stats()

    def _start_run(self) -> int | None:
        try:
            with self._database.session_scope() as session:
                return KbRepository(session).start_sync_run().id
        except Exception:  # noqa: BLE001 - журнал не должен мешать синхронизации
            logger.exception("Не удалось создать запись журнала синхронизации")
            return None

    def _finish_run(
        self, run_id: int | None, result: KnowledgeBaseSyncResult, *, status: SyncStatus
    ) -> None:
        if run_id is None:
            return
        try:
            from sqlalchemy import select

            from bot.db.models import KbSyncRun

            with self._database.session_scope() as session:
                run = session.scalar(select(KbSyncRun).where(KbSyncRun.id == run_id))
                if run is None:
                    return
                KbRepository(session).finish_sync_run(
                    run,
                    status=status,
                    documents_total=result.documents_total,
                    documents_updated=result.documents_updated,
                    chunks_total=result.chunks_total,
                    error=result.error,
                )
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось обновить журнал синхронизации")


def source_from_chunk(document_path: str, title: str | None, heading: str | None, content: str) -> Source:
    """Собрать :class:`Source` из фрагмента документа."""
    return Source(
        title=heading or title or Path(document_path).stem,
        path=document_path,
        url=f"https://github.com/hhru/api/blob/master/{document_path}",
        snippet=strip_markdown(content)[:400],
    )


__all__ = [
    "DocFile",
    "HhDocsLoader",
    "KnowledgeBaseSyncResult",
    "KnowledgeBaseSynchronizer",
    "build_title",
    "source_from_chunk",
    "split_markdown",
    "strip_markdown",
]
