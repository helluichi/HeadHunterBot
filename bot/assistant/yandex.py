"""Интеграция с Yandex Assistant (Yandex Cloud AI Studio, RAG).

Используются REST-методы AI Studio (v1), авторизация — API-ключ сервисного
аккаунта в заголовке ``Authorization: Api-Key <ключ>`` + ``x-folder-id``:

* ``POST /assistants/v1/threads`` — создать диалог (thread);
* ``POST /assistants/v1/threads/{threadId}/messages`` — добавить сообщение;
* ``POST /assistants/v1/runs`` — запустить ассистента на диалоге;
* ``GET  /assistants/v1/runs/{runId}`` — узнать статус и результат запуска;
* ``GET  /assistants/v1/messages?threadId=...`` — получить сообщения диалога;
* ``POST /files/v1/files`` — загрузить документ базы знаний;
* ``POST /assistants/v1/searchindexes`` — создать поисковый индекс (RAG);
* ``POST /assistants/v1/searchindexes/{indexId}/documents`` — проиндексировать файл.

Имена эндпоинтов собраны в :class:`YandexEndpoints`, чтобы их можно было
поправить в одном месте при изменении API.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from bot.assistant.base import Answer, Source
from bot.config import YandexSettings

logger = logging.getLogger(__name__)

#: Запуск считается завершённым в этих статусах.
_FINAL_RUN_STATUSES = {"COMPLETED", "FAILED", "CANCELLED"}


class YandexAssistantError(RuntimeError):
    """Ошибка при обращении к Yandex Cloud AI Studio."""


@dataclass(frozen=True, slots=True)
class YandexEndpoints:
    """Пути REST API (меняются только здесь).

    Внимание: у AI Studio свой хост — ``rest-assistant.api.cloud.yandex.net``
    (на ``llm.api.cloud.yandex.net`` эти методы отдают 404).
    Регистр путей значим: ``searchIndex``, а не ``searchindexes``.
    """

    threads: str = "/assistants/v1/threads"
    thread_messages: str = "/assistants/v1/threads/{thread_id}/messages"
    runs: str = "/assistants/v1/runs"
    run: str = "/assistants/v1/runs/{run_id}"
    messages: str = "/assistants/v1/messages"
    files: str = "/files/v1/files"
    search_indexes: str = "/assistants/v1/searchIndex"
    search_index: str = "/assistants/v1/searchIndex/{index_id}"
    search_index_documents: str = "/assistants/v1/searchIndexFile"
    operation: str = "/operations/{operation_id}"


class YandexAssistant:
    """Провайдер ответов Yandex Assistant + YandexGPT 5 (RAG по базе знаний)."""

    name = "yandex"

    def __init__(
        self,
        settings: YandexSettings,
        client: httpx.AsyncClient | None = None,
        *,
        endpoints: YandexEndpoints | None = None,
    ) -> None:
        self._settings = settings
        self._endpoints = endpoints or YandexEndpoints()
        self._own_client = client is None
        self._client = client or self._build_client()
        self._search_index_id = settings.search_index_id
        #: Имя документа -> ID файла в Yandex Cloud (для создания индекса).
        self._files: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._settings.api_base_url,
            headers={
                "Authorization": f"Api-Key {self._settings.api_key}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(self._settings.run_timeout, connect=15.0),
        )

    async def close(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def __aenter__(self) -> YandexAssistant:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    @property
    def search_index_id(self) -> str:
        """ID поискового индекса (создаётся при первой синхронизации)."""
        return self._search_index_id

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Выполнить запрос и превратить ошибки в :class:`YandexAssistantError`."""
        try:
            response = await self._client.request(method, path, json=json_body, params=params)
        except httpx.HTTPError as exc:
            raise YandexAssistantError(f"Сетевая ошибка при обращении к Yandex Cloud: {exc}") from exc

        if response.status_code >= 400:
            raise YandexAssistantError(
                f"Yandex Cloud {method} {path} → HTTP {response.status_code}: "
                f"{_extract_error(response)}"
            )
        return response

    # ------------------------------------------------------------------
    # Основной сценарий: вопрос → ответ
    # ------------------------------------------------------------------
    async def answer(self, question: str, *, history: list[tuple[str, str]] | None = None) -> Answer:
        """Задать вопрос ассистенту и дождаться ответа.

        :param question: текст вопроса разработчика.
        :param history: предыдущие реплики [("user"|"assistant", текст)].
        """
        started = time.perf_counter()

        thread_id = await self._create_thread(history or [])
        await self._post_message(thread_id, question)
        run = await self._create_run(thread_id)
        run = await self._wait_run(str(run["id"]))
        text, sources, usage = await self._collect_answer(thread_id, run)

        return Answer(
            text=text,
            sources=sources,
            provider=self.name,
            latency_ms=int((time.perf_counter() - started) * 1000),
            prompt_tokens=usage.get("promptTokens"),
            completion_tokens=usage.get("completionTokens"),
        )

    async def _create_thread(self, history: list[tuple[str, str]]) -> str:
        """Создать диалог.

        История диалога не передаётся при создании thread: сервис принимает
        только текст сообщения, а роль в ``author`` задаётся отдельной сущностью.
        Контекст беседы модели даёт сама база знаний, поэтому ограничиваемся
        названием thread'а.
        """
        body: dict[str, Any] = {
            "folderId": self._settings.folder_id,
            "name": f"max-chat-{int(time.time())}",
        }
        data = (await self._request("POST", self._endpoints.threads, json_body=body)).json()
        thread_id = str(data.get("id") or "")
        if not thread_id:
            raise YandexAssistantError(f"Не удалось создать диалог: {data}")
        return thread_id

    async def _post_message(self, thread_id: str, question: str) -> None:
        """Добавить сообщение пользователя в диалог.

        Сообщения создаются общим методом ``POST /assistants/v1/messages``
        с обязательными ``threadId`` и ``content`` (content — объект,
        а не массив частей верхнего уровня).
        """
        await self._request(
            "POST",
            self._endpoints.messages,
            json_body={
                "folderId": self._settings.folder_id,
                "threadId": thread_id,
                "content": {
                    "content": [{"type": "text", "text": {"content": question}}]
                },
            },
        )

    async def _create_run(self, thread_id: str) -> dict[str, Any]:
        """Запустить ассистента на диалоге."""
        body = {
            "assistantId": self._settings.assistant_id,
            "threadId": thread_id,
            "stream": False,
        }
        data = (await self._request("POST", self._endpoints.runs, json_body=body)).json()
        if "id" not in data:
            raise YandexAssistantError(f"Не удалось создать запуск ассистента: {data}")
        return data

    async def _wait_run(self, run_id: str) -> dict[str, Any]:
        """Дождаться завершения запуска (polling).

        Статус приходит внутри ``state`` (``{"state": {"status": "COMPLETED"}}``),
        а не в корне объекта запуска.
        """
        deadline = time.monotonic() + self._settings.run_timeout
        delay = max(0.2, self._settings.poll_interval)
        path = self._endpoints.run.format(run_id=run_id)

        while time.monotonic() < deadline:
            run = (await self._request("GET", path)).json()
            status = _run_status(run)

            if status in _FINAL_RUN_STATUSES:
                if status != "COMPLETED":
                    raise YandexAssistantError(
                        f"Запуск ассистента завершился статусом {status}: "
                        f"{_run_state(run).get('error') or run}"
                    )
                return run

            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 2.0)

        raise YandexAssistantError(
            f"Ассистент не ответил за {self._settings.run_timeout} секунд (запуск {run_id})"
        )

    async def _collect_answer(
        self, thread_id: str, run: dict[str, Any]
    ) -> tuple[str, list[Source], dict[str, int]]:
        """Достать текст ответа, источники и статистику токенов.

        Основной источник текста — ``state.completed_message``; если его нет,
        добираем последнее сообщение ассистента из диалога.
        """
        state = _run_state(run)
        completed = state.get("completedMessage") or state.get("completed_message") or {}
        text = _message_text(completed) if isinstance(completed, dict) else ""

        sources: list[Source] = []
        if isinstance(completed, dict) and completed.get("citations"):
            sources = _collect_sources([completed])

        if not text:
            messages = await self._list_messages(thread_id)
            for message in reversed(messages):
                if _message_role(message) != "assistant":
                    continue
                text = _message_text(message)
                if text:
                    break
            if not sources:
                sources = _collect_sources(messages)

        if not text:
            raise YandexAssistantError("Ассистент вернул пустой ответ")

        usage = run.get("usage") or {}
        return (
            text.strip(),
            sources,
            {
                "promptTokens": _as_int(usage.get("promptTokens")),
                "completionTokens": _as_int(usage.get("completionTokens")),
            },
        )

    async def _list_messages(self, thread_id: str) -> list[dict[str, Any]]:
        """Получить сообщения диалога (ответ может приходить потоком JSON-строк)."""
        response = await self._request(
            "GET", self._endpoints.messages, params={"threadId": thread_id}
        )

        messages: list[dict[str, Any]] = []
        for line in response.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                messages.append(payload.get("message") or payload)

        if not messages:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                messages = [payload.get("message") or payload]

        return messages

    # ------------------------------------------------------------------
    # Наполнение базы знаний
    # ------------------------------------------------------------------
    async def upload_document(
        self, name: str, content: str, *, source_url: str | None = None
    ) -> str:
        """Загрузить документ в облако (``POST /files/v1/files``).

        Файл только создаётся; в поисковый индекс он попадает общим вызовом
        :meth:`rebuild_index` — индекс требует непустой ``fileIds`` при создании.

        :return: ID файла в Yandex Cloud.
        """
        body = {
            "folderId": self._settings.folder_id,
            "name": name,
            "mimeType": "text/markdown",
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }
        if source_url:
            body["description"] = source_url

        data = (await self._request("POST", self._endpoints.files, json_body=body)).json()
        file_id = str(data.get("id") or "")
        if not file_id:
            raise YandexAssistantError(f"Не удалось загрузить документ {name}")

        self._files[name] = file_id
        return file_id

    @property
    def file_ids(self) -> list[str]:
        """ID загруженных в облако файлов."""
        return list(self._files.values())

    async def rebuild_index(self) -> str:
        """Создать поисковый индекс из загруженных файлов.

        API не позволяет создать индекс без файлов (``empty file_ids``),
        поэтому индекс создаётся один раз после загрузки документов.
        """
        if self._search_index_id:
            return self._search_index_id

        file_ids = self.file_ids
        if not file_ids:
            raise YandexAssistantError("Нет загруженных файлов для индексации")

        body: dict[str, Any] = {
            "folderId": self._settings.folder_id,
            "name": self._settings.search_index_name,
            "description": "База знаний API HH.ru (документация hhru/api)",
            "fileIds": file_ids,
            "textSearchIndex": {},
        }
        data = (await self._request("POST", self._endpoints.search_indexes, json_body=body)).json()
        index_id = _resource_id(data)
        if not index_id:
            raise YandexAssistantError(f"Не удалось создать поисковый индекс: {data}")

        self._search_index_id = index_id
        logger.info(
            "Создан поисковый индекс Yandex Cloud: %s (файлов: %d)", index_id, len(file_ids)
        )
        return index_id

    async def ensure_search_index(self) -> str:
        """Вернуть ID поискового индекса; создать, если его ещё нет."""
        if self._search_index_id:
            return self._search_index_id
        return await self.rebuild_index()

    async def recreate_index(self) -> str:
        """Пересоздать индекс с нуля (полная переиндексация)."""
        self._search_index_id = ""
        return await self.rebuild_index()

    async def wait_operation(self, operation: dict[str, Any]) -> dict[str, Any]:
        """Дождаться завершения асинхронной операции Yandex Cloud."""
        operation_id = str(operation.get("id") or "")
        if not operation_id or operation.get("done"):
            return operation

        deadline = time.monotonic() + self._settings.run_timeout
        path = self._endpoints.operation.format(operation_id=operation_id)

        while time.monotonic() < deadline:
            data = (await self._request("GET", path)).json()
            if data.get("done"):
                if data.get("error"):
                    raise YandexAssistantError(f"Операция завершилась ошибкой: {data['error']}")
                return data
            await asyncio.sleep(max(0.5, self._settings.poll_interval))

        raise YandexAssistantError(f"Операция {operation_id} не завершилась за отведённое время")


# ---------------------------------------------------------------------------
# Разбор ответов API
# ---------------------------------------------------------------------------
def _extract_error(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(data, dict):
        return str(data.get("message") or data.get("error") or data)[:300]
    return str(data)[:300]


def _resource_id(data: dict[str, Any]) -> str:
    """Достать ID ресурса из ответа API (в т.ч. из объекта операции)."""
    for key in ("id", "searchIndexId", "fileId"):
        value = data.get(key)
        if value:
            return str(value)

    nested = data.get("metadata") or data.get("response") or {}
    if isinstance(nested, dict):
        for key in ("searchIndexId", "id"):
            value = nested.get(key)
            if value:
                return str(value)
    return ""


def _run_state(run: dict[str, Any]) -> dict[str, Any]:
    """Вернуть состояние запуска (``run["state"]``)."""
    state = run.get("state")
    return state if isinstance(state, dict) else {}


def _run_status(run: dict[str, Any]) -> str:
    """Статус запуска в верхнем регистре (``PENDING``, ``COMPLETED``, …)."""
    return str(_run_state(run).get("status") or run.get("status") or "").upper()


def _message_role(message: dict[str, Any]) -> str:
    """Роль автора сообщения в нижнем регистре."""
    author = message.get("author") or {}
    return str((author.get("role") if isinstance(author, dict) else "") or message.get("role") or "").lower()


def _message_text(message: dict[str, Any]) -> str:
    """Собрать текст сообщения.

    Поддерживаются две формы::
        {"content": {"content": [{"text": {"content": "..."}}]}}
        {"content": [{"text": {"content": "..."}}]}
    """
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        content = content.get("content")
    if not isinstance(content, list):
        return ""

    chunks: list[str] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if isinstance(text, dict):
            chunks.append(str(text.get("content") or ""))
        elif isinstance(text, str):
            chunks.append(text)
    return "".join(chunks).strip()


def _collect_sources(messages: list[dict[str, Any]]) -> list[Source]:
    """Собрать источники из цитат ответа ассистента."""
    sources: list[Source] = []
    seen: set[str] = set()

    for message in messages:
        for citation in message.get("citations") or []:
            for source in (citation or {}).get("sources") or []:
                chunk = (source or {}).get("chunk") or {}
                source_file = chunk.get("sourceFile") or {}
                name = str(source_file.get("name") or "Документация")
                if name in seen:
                    continue
                seen.add(name)
                sources.append(
                    Source(
                        title=name,
                        path=name,
                        url=str(source_file.get("url") or "") or None,
                        snippet=_message_text(chunk)[:300],
                    )
                )
    return sources[:5]


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = ["YandexAssistant", "YandexAssistantError", "YandexEndpoints", "SYSTEM_PROMPT"]

from bot.assistant.prompts import SYSTEM_PROMPT  # noqa: E402  (реэкспорт для удобства)
