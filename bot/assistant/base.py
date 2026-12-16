"""Базовые типы провайдеров ответов.

Провайдер — это тот, кто умеет отвечать на вопрос разработчика по API HH.ru.
Общий модуль приложения не знает, Yandex это или локальный поиск.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(slots=True)
class Source:
    """Источник ответа: раздел документации API HH.ru."""

    title: str
    path: str
    url: str | None = None
    snippet: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "path": self.path,
            "url": self.url or "",
            "snippet": self.snippet,
        }

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> Source:
        return cls(
            title=data.get("title") or "",
            path=data.get("path") or "",
            url=data.get("url") or None,
            snippet=data.get("snippet") or "",
        )


@dataclass(slots=True)
class Answer:
    """Ответ ассистента."""

    text: str
    sources: list[Source] = field(default_factory=list)
    provider: str = "unknown"
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def sources_as_dicts(self, limit: int = 5) -> list[dict[str, str]]:
        """Источники в виде словарей — так они сохраняются в БД (JSON)."""
        return [source.to_dict() for source in self.sources[:limit]]


@runtime_checkable
class AnswerProvider(Protocol):
    """Контракт провайдера ответов."""

    name: str

    async def answer(self, question: str, *, history: list[tuple[str, str]] | None = None) -> Answer:
        """Ответить на вопрос пользователя.

        :param question: текст вопроса.
        :param history: предыдущие реплики [("user"|"assistant", текст)].
        """
        ...  # pragma: no cover - протокол


__all__ = ["Answer", "AnswerProvider", "Source"]
