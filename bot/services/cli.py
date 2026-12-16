"""Сервисные сценарии: проверка конфигурации и синхронизация базы знаний.

Запуск::

    python -m bot.main check     # проверить настройки и доступность сервисов
    python -m bot.main sync      # скачать документацию и обновить базу знаний
"""

from __future__ import annotations

import asyncio
import logging

from bot.assistant.kb import KnowledgeBaseSynchronizer
from bot.assistant.prompts import SYSTEM_PROMPT
from bot.config import Settings
from bot.db.session import init_database
from bot.max.client import MaxApiError, MaxClient

logger = logging.getLogger(__name__)


async def check_settings(settings: Settings) -> None:
    """Проверить конфигурацию, БД и доступность MAX."""
    print("== Проверка конфигурации ==")

    problems = settings.validate()
    if problems:
        for problem in problems:
            print(f"[!] {problem}")
    else:
        print("[+] Обязательные параметры заполнены")

    # --- База данных ---------------------------------------------------
    try:
        database = init_database(settings.database)
        print(f"[+] PostgreSQL: доступна ({database.url})")
        database.dispose()
    except Exception as exc:  # noqa: BLE001 - отчёт для пользователя
        print(f"[!] PostgreSQL недоступна: {exc}")

    # --- MAX -----------------------------------------------------------
    client = MaxClient(settings.max)
    try:
        if settings.max.dry_run:
            print("[+] MAX: режим dry-run, запросы не отправляются")
        elif not settings.max.bot_token:
            print("[!] MAX: не задан MAX_BOT_TOKEN")
        else:
            me = await client.get_me()
            print(f"[+] MAX: бот «{me.name}» (@{me.username})")
    except MaxApiError as exc:
        print(f"[!] MAX: {exc}")
    finally:
        await client.close()

    # --- Yandex --------------------------------------------------------
    provider = "локальный поиск (Yandex не настроен)"
    if settings.yandex.is_configured:
        provider = f"Yandex Assistant ({settings.yandex.assistant_id})"
    print(f"[+] Провайдер ответов: {provider}")
    print(f"[i] ASSISTANT_PROVIDER={settings.yandex.provider}")
    print("\nИнструкция для ассистента (поле «Инструкция» в AI Studio):")
    print(SYSTEM_PROMPT)


async def sync_knowledge_base(settings: Settings) -> None:
    """Скачать документацию API HH.ru и обновить базу знаний."""
    database = init_database(settings.database)
    try:
        synchronizer = KnowledgeBaseSynchronizer(
            database, settings.knowledge_base, settings.yandex
        )
        print("Скачиваю документацию hhru/api ...")
        result = await synchronizer.sync()
        print(result.as_text())
        print(f"Длительность: {result.duration_sec:.1f} c")
        if result.stats:
            print(
                "В базе данных: документов {documents}, фрагментов {chunks}".format(**result.stats)
            )
    finally:
        database.dispose()


async def ask_once(settings: Settings, question: str) -> None:
    """Задать один вопрос ассистенту из командной строки (отладка)."""
    from bot.core.app import Application

    app = Application(settings)
    try:
        from bot.core.orchestrator import IncomingContext

        reply = await app.service.handle(
            IncomingContext(chat_id=0, user_id=0, text=question)
        )
        print(f"[{reply.provider}] {reply.text}")
    finally:
        await app.close()


def main(argv: list[str] | None = None) -> None:
    """Точка входа CLI: run | poll | sync | check | ask."""
    import sys

    from bot.config import init_settings, setup_logging

    args = list(argv if argv is not None else sys.argv[1:])
    command = args[0] if args else "poll"
    settings = init_settings()
    setup_logging(settings.app.log_level)

    if command == "check":
        asyncio.run(check_settings(settings))
    elif command == "sync":
        asyncio.run(sync_knowledge_base(settings))
    elif command == "ask":
        question = " ".join(args[1:]) or "Как получить список вакансий?"
        asyncio.run(ask_once(settings, question))
    elif command == "poll":
        from bot.max.polling import run_polling

        asyncio.run(run_polling(settings))
    elif command == "run":
        run_webhook(settings)
    else:
        print(f"Неизвестная команда: {command}")
        print("Доступные команды: run, poll, sync, check, ask")
        raise SystemExit(2)


def run_webhook(settings: Settings) -> None:
    """Запустить webhook-сервер (uvicorn)."""
    import uvicorn

    from bot.web.app import create_app

    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=8443,
        log_level=settings.app.log_level.lower(),
    )


__all__ = ["ask_once", "check_settings", "main", "run_webhook", "sync_knowledge_base"]
