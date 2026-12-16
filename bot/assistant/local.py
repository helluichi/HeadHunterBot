"""Локальный провайдер ответов: поиск по базе знаний в PostgreSQL.

Нужен в двух случаях:

* офлайн-демонстрация и тесты — работают без ключей Yandex Cloud;
* резерв, когда Yandex Cloud недоступен (``YANDEX_FALLBACK_TO_LOCAL=true``).

Это честный BM25-подобный поиск по фрагментам документации: бот не выдумывает
факты, а цитирует найденные разделы.
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter
from dataclasses import dataclass

from sqlalchemy.orm import selectinload

from bot.assistant.base import Answer, Source
from bot.assistant.kb import strip_markdown
from bot.assistant.prompts import NO_ANSWER_TEXT
from bot.db.models import KbChunk
from bot.db.repository import KbRepository
from bot.db.session import Database

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[\w\-]{3,}", flags=re.UNICODE)

#: Частые слова, не несущие смысла при поиске.
_STOPWORDS = frozenset(
    {
        "как", "что", "где", "когда", "какой", "какая", "какие", "это", "для",
        "или", "при", "без", "над", "под", "про", "через", "можно", "нужно",
        "есть", "быть", "был", "была", "были", "так", "там", "тут", "все",
        "весь", "если", "чтобы", "чем", "тот", "этот", "его", "она", "они",
        "мне", "мой", "ваш", "вас", "вам", "the", "and", "for", "with", "from",
        "this", "that", "you", "are", "how", "what",
    }
)

#: Минимальная оценка BM25 — отсекает случайные совпадения.
_MIN_SCORE = 0.2
#: Минимальная доля слов вопроса, найденных во фрагменте.
#: Защищает от выдачи первого попавшегося раздела на посторонний вопрос.
_MIN_COVERAGE = 0.5


def tokenize(text: str) -> list[str]:
    """Разбить текст на значимые слова (нижний регистр, без стоп-слов)."""
    return [word for word in _WORD_RE.findall(text.lower()) if word not in _STOPWORDS]


@dataclass(slots=True)
class _Scored:
    chunk: KbChunk
    score: float
    coverage: float = 0.0


class LocalAssistant:
    """Поиск по базе знаний без внешних сервисов."""

    name = "local"

    def __init__(self, database: Database, *, top_k: int = 5) -> None:
        self._database = database
        self._top_k = max(1, top_k)

    async def answer(self, question: str, *, history: list[tuple[str, str]] | None = None) -> Answer:
        """Найти релевантные фрагменты документации и собрать из них ответ."""
        started = time.perf_counter()
        query_tokens = tokenize(question)

        with self._database.session_scope() as session:
            chunks = list(
                session.query(KbChunk).options(selectinload(KbChunk.document)).all()
            )

        scored = self._rank(chunks, query_tokens) if query_tokens else []
        latency_ms = int((time.perf_counter() - started) * 1000)

        if not scored:
            return Answer(text=NO_ANSWER_TEXT, provider=self.name, latency_ms=latency_ms)

        sources = [self._to_source(item.chunk) for item in scored[: self._top_k]]
        text = self._compose_answer(scored[: self._top_k])

        return Answer(text=text, sources=sources, provider=self.name, latency_ms=latency_ms)

    # ------------------------------------------------------------------
    # Ранжирование
    # ------------------------------------------------------------------
    def _rank(self, chunks: list[KbChunk], query_tokens: list[str]) -> list[_Scored]:
        """BM25-подобная оценка релевантности фрагментов."""
        if not chunks or not query_tokens:
            return []

        query_set = set(query_tokens)
        corpus_size = len(chunks)
        tokenized = [tokenize(chunk.content) for chunk in chunks]
        average_length = sum(len(tokens) for tokens in tokenized) / max(1, corpus_size)

        document_frequency: Counter[str] = Counter()
        for tokens in tokenized:
            document_frequency.update(set(tokens) & query_set)

        scored: list[_Scored] = []
        k1, b = 1.5, 0.75

        for chunk, tokens in zip(chunks, tokenized, strict=True):
            if not tokens:
                continue
            frequencies = Counter(token for token in tokens if token in query_set)
            if not frequencies:
                continue

            heading_tokens = set(tokenize(chunk.heading or ""))
            # Слова в названии документа/пути — сильный признак темы раздела.
            document_tokens = set(tokenize(chunk.document.title or "")) | set(
                tokenize(chunk.document.path.replace("_", " ").replace(".md", ""))
            )
            length = len(tokens)
            score = 0.0

            for token, frequency in frequencies.items():
                df = max(1, document_frequency[token])
                idf = math.log(1 + (corpus_size - df + 0.5) / (df + 0.5))
                denominator = frequency + k1 * (1 - b + b * length / max(1.0, average_length))
                score += idf * (frequency * (k1 + 1)) / denominator
                if token in heading_tokens:
                    score += 1.5  # совпадение в заголовке раздела — сильный сигнал
                if token in document_tokens:
                    score += 0.8  # тема документа совпала с вопросом

            # Учитываем и «покрытие»: сколько слов вопроса нашлось во фрагменте.
            coverage = len(frequencies) / max(1, len(query_set))
            if score >= _MIN_SCORE and coverage >= _MIN_COVERAGE:
                scored.append(_Scored(chunk=chunk, score=score, coverage=coverage))

        scored.sort(key=lambda item: (item.score, item.coverage), reverse=True)
        return scored

    @staticmethod
    def _to_source(chunk: KbChunk) -> Source:
        document = chunk.document
        return Source(
            title=chunk.heading or document.title or document.path,
            path=document.path,
            url=document.source_url,
            snippet=strip_markdown(chunk.content)[:300],
        )

    @staticmethod
    def _compose_answer(scored: list[_Scored]) -> str:
        """Собрать ответ из самых релевантных фрагментов документации."""
        lines = ["Нашёл в документации API HH.ru следующее:"]
        for index, item in enumerate(scored, start=1):
            chunk = item.chunk
            document = chunk.document
            heading = chunk.heading or document.title or document.path
            lines.append(f"\n{index}. {heading}")
            lines.append(_trim(chunk.content, 900))
        return "\n".join(lines)


def _trim(text: str, limit: int) -> str:
    """Обрезать текст по границе абзаца/строки, не разрывая слово."""
    text = text.strip()
    if len(text) <= limit:
        return text

    window = text[:limit]
    for separator in ("\n\n", "\n", ". ", " "):
        cut = window.rfind(separator)
        if cut > limit * 0.6:
            return window[:cut].rstrip() + "…"
    return window.rstrip() + "…"


def kb_stats(database: Database) -> dict[str, int]:
    """Статистика базы знаний (для команды /stats)."""
    with database.session_scope() as session:
        return KbRepository(session).stats()


__all__ = ["LocalAssistant", "kb_stats", "tokenize"]
