"""Общие фикстуры тестов.

Тесты используют SQLite вместо PostgreSQL: ORM-модели и репозитории
одинаково работают с обеими СУБД, поэтому логику можно проверять
без запущенного сервера базы данных.
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from bot.config import (
    AppSettings,
    DatabaseSettings,
    KnowledgeBaseSettings,
    MaxSettings,
    Settings,
    YandexSettings,
)
from bot.core.orchestrator import BotService
from bot.db.session import Database

#: Каталог для временных файлов тестов (внутри проекта — он гарантированно
#: доступен на запись, в отличие от системного TEMP в некоторых окружениях).
_TMP_ROOT = Path(__file__).resolve().parent.parent / ".tmp" / "pytest"

#: Переменные, которые должны быть «пустыми» в тестах, чтобы результат
#: не зависел от локального файла .env разработчика.
_ENV_NAMES = (
    "APP_ENV",
    "LOG_LEVEL",
    "ADMIN_MAX_USER_IDS",
    "DATABASE_URL",
    "MAX_BOT_TOKEN",
    "MAX_DRY_RUN",
    "MAX_WEBHOOK_SECRET",
    "MAX_WEBHOOK_URL",
    "MAX_API_BASE_URL",
    "ASSISTANT_PROVIDER",
    "YANDEX_API_KEY",
    "YANDEX_FOLDER_ID",
    "YANDEX_ASSISTANT_ID",
    "YANDEX_FALLBACK_TO_LOCAL",
    "HH_DOCS_REPO",
    "HH_DOCS_REF",
    "HH_DOCS_PATH",
    "HH_DOCS_DIR",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Изолировать тесты от локального .env-файла проекта."""
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def tmp_path() -> Iterator[Path]:
    """Временный каталог теста (свой, вместо стандартной фикстуры pytest)."""
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _TMP_ROOT / f"case-{uuid.uuid4().hex}"
    path.mkdir(mode=0o777, parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture()
def database(tmp_path: Path) -> Iterator[Database]:
    """База данных SQLite в файле (быстро и без внешних сервисов)."""
    settings = DatabaseSettings(url=f"sqlite+pysqlite:///{tmp_path / 'test.db'}")
    database = Database(settings)
    database.connect()
    database.create_all()
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    """Настройки для тестов: локальный провайдер, dry-run для MAX."""
    return Settings(
        app=AppSettings(env="test", history_depth=6, admin_ids=("1",)),
        database=DatabaseSettings(url=f"sqlite+pysqlite:///{tmp_path / 'test.db'}"),
        max=MaxSettings(bot_token="test-token", dry_run=True, webhook_secret="secret"),
        yandex=YandexSettings(provider="local", fallback_to_local=True, top_k=3),
        knowledge_base=KnowledgeBaseSettings(local_dir=tmp_path / "docs", max_docs=2),
    )


@pytest.fixture()
def service(settings: Settings, database: Database) -> BotService:
    """Сервис обработки сообщений с локальным провайдером."""
    return BotService(settings, database)
