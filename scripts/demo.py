"""Демонстрация работы бота без мессенджера и без облачных ключей.

Скрипт показывает полный цикл «вопрос → поиск в базе знаний → ответ → запись
в БД» на локальной копии документации API HH.ru. Удобен для отладки и для
записи видео-демонстрации в части «как бот отвечает».

Запуск::

    python -m scripts.demo              # вопросы из встроенного списка
    python -m scripts.demo "ваш вопрос" # один свой вопрос
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Позволяем запускать файл напрямую: python scripts/demo.py
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.assistant.kb import KnowledgeBaseSynchronizer  # noqa: E402
from bot.config import init_settings  # noqa: E402
from bot.core.app import Application  # noqa: E402
from bot.core.orchestrator import IncomingContext  # noqa: E402

DEFAULT_QUESTIONS = [
    "Как получить список вакансий по городу Москва?",
    "Какие заголовки нужны для авторизации приложения?",
    "Как отправить отклик на вакансию?",
    "Что означают ошибки 403 и 429?",
]


async def main(questions: list[str]) -> None:
    """Прогнать вопросы через общий модуль бота и напечатать ответы."""
    settings = init_settings()
    app = Application(settings)

    try:
        # 1. Обновляем базу знаний, если она пуста.
        with app.database.session_scope() as session:
            from sqlalchemy import func, select

            from bot.db.models import KbChunk

            chunks = int(session.scalar(select(func.count()).select_from(KbChunk)) or 0)

        if chunks == 0:
            print("База знаний пуста — скачиваю документацию hhru/api ...")
            synchronizer = KnowledgeBaseSynchronizer(
                app.database, settings.knowledge_base, settings.yandex
            )
            result = await synchronizer.sync(upload_to_yandex=False)
            print(result.as_text(), "\n")

        # 2. Задаём вопросы.
        for index, question in enumerate(questions, start=1):
            print("=" * 78)
            print(f"Вопрос {index}: {question}")
            print("-" * 78)

            reply = await app.service.handle(
                IncomingContext(chat_id=1, user_id=1, text=question)
            )
            print(reply.text)
            print(
                f"\n[провайдер: {reply.provider}; "
                f"источников: {len(reply.sources)}; "
                f"задержка: {reply.latency_ms} мс]"
            )

        # 3. Показываем, что история сохранилась в БД.
        print("=" * 78)
        print(app.service.stats_text())
    finally:
        await app.close()


if __name__ == "__main__":
    custom = sys.argv[1:]
    asyncio.run(main(custom or DEFAULT_QUESTIONS))
