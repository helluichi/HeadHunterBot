"""Конфигурация приложения.

Модуль — единственное место, где читаются «секретные» данные. Все они
хранятся в ``.env``-файле и загружаются в программу функцией :func:`load_env`,
как требует практика.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE: Final[Path] = PROJECT_ROOT / ".env"

_TRUE_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "y", "on", "да"})
_FALSE_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "no", "n", "off", "нет"})


# ---------------------------------------------------------------------------
# Загрузка .env
# ---------------------------------------------------------------------------
def load_env(path: str | os.PathLike[str] | None = None, *, override: bool = False) -> dict[str, str]:
    """Загрузить переменные из ``.env``-файла в окружение процесса.

    Это та самая «команда load_env()», через которую в программу попадают
    все секреты (токены, пароли, ключи API). Файл ``.env`` не хранится
    в репозитории — в Git лежит только шаблон ``.env.example``.

    :param path: путь к файлу; по умолчанию ``<корень проекта>/.env``.
    :param override: перезаписывать ли уже установленные переменные окружения.
    :return: словарь загруженных переменных (пустой, если файла нет).
    :raises FileNotFoundError: если путь задан явно, но файл не существует.
    """
    env_path = Path(path) if path is not None else DEFAULT_ENV_FILE
    env_path = env_path.expanduser()

    if not env_path.is_absolute():
        env_path = PROJECT_ROOT / env_path

    if not env_path.exists():
        if path is not None:
            raise FileNotFoundError(f"Не найден файл конфигурации: {env_path}")
        logger.warning(
            "Файл .env не найден (%s). Будут использованы только переменные окружения. "
            "Скопируйте .env.example в .env и заполните значения.",
            env_path,
        )
        return {}

    loaded = load_dotenv(dotenv_path=env_path, override=override, encoding="utf-8")
    if not loaded:
        logger.warning("Файл %s найден, но не содержит переменных или уже был загружен.", env_path)
        return {}

    values = {
        key: value
        for key, value in os.environ.items()
        if key in _read_env_keys(env_path)
    }
    logger.info("Загружено переменных из %s: %d", env_path.name, len(values))
    return values


def _read_env_keys(path: Path) -> set[str]:
    """Вернуть список имён переменных, объявленных в файле."""
    keys: set[str] = set()
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            keys.add(line.split("=", 1)[0].strip().removeprefix("export ").strip())
    except OSError:  # pragma: no cover - файл только что проверен на существование
        logger.exception("Не удалось прочитать %s", path)
    return keys


# ---------------------------------------------------------------------------
# Парсеры значений
# ---------------------------------------------------------------------------
def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _get_int(name: str, default: int) -> int:
    raw = _get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Переменная %s=%r не является целым числом, беру %s", name, raw, default)
        return default


def _get_float(name: str, default: float) -> float:
    raw = _get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("Переменная %s=%r не является числом, беру %s", name, raw, default)
        return default


def _get_bool(name: str, default: bool) -> bool:
    raw = _get(name).lower()
    if not raw:
        return default
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    logger.warning("Переменная %s=%r не является булевым значением, беру %s", name, raw, default)
    return default


def _get_list(name: str) -> tuple[str, ...]:
    raw = _get(name)
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class AppSettings:
    """Общие настройки приложения."""

    env: str = "development"
    log_level: str = "INFO"
    answer_max_chars: int = 3500
    history_depth: int = 8
    admin_ids: tuple[str, ...] = ()

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"prod", "production"}


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    """Параметры подключения к PostgreSQL (SQLAlchemy)."""

    url: str = ""
    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 10

    @property
    def is_sqlite(self) -> bool:
        return self.url.startswith("sqlite")

    @property
    def safe_url(self) -> str:
        """URL без пароля — для логов и README."""
        if "@" not in self.url:
            return self.url
        head, tail = self.url.split("@", 1)
        scheme, _, credentials = head.partition("://")
        if not credentials:
            return self.url
        user = credentials.split(":", 1)[0]
        return f"{scheme}://{user}:***@{tail}"


@dataclass(frozen=True, slots=True)
class MaxSettings:
    """Настройки интеграции с мессенджером MAX."""

    bot_token: str = ""
    api_base_url: str = "https://platform-api2.max.ru"
    request_timeout: int = 30
    poll_timeout: int = 30
    poll_limit: int = 100
    webhook_secret: str = ""
    webhook_url: str = ""
    ca_bundle: str | None = None
    dry_run: bool = False

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token) or self.dry_run


@dataclass(frozen=True, slots=True)
class YandexSettings:
    """Настройки Yandex Cloud AI Studio (Assistants + YandexGPT 5)."""

    provider: str = "yandex"
    api_key: str = ""
    folder_id: str = ""
    assistant_id: str = ""
    search_index_id: str = ""
    search_index_name: str = "hh-api-docs"
    model_uri: str = "gpt://yandexgpt/latest"
    api_base_url: str = "https://llm.api.cloud.yandex.net"
    run_timeout: int = 60
    poll_interval: float = 1.0
    top_k: int = 5
    fallback_to_local: bool = True

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.folder_id and self.assistant_id)

    @property
    def use_local_provider(self) -> bool:
        return self.provider.lower() == "local" or not self.is_configured


@dataclass(frozen=True, slots=True)
class KnowledgeBaseSettings:
    """Параметры базы знаний (документация API HH.ru)."""

    repo: str = "hhru/api"
    ref: str = "master"
    docs_path: str = "docs"
    local_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "hh_docs")
    chunk_size: int = 1500
    chunk_overlap: int = 200
    min_chunk_size: int = 120
    max_docs: int = 0
    sync_on_start: bool = False
    request_timeout: int = 30
    concurrency: int = 8


@dataclass(frozen=True, slots=True)
class Settings:
    """Корневой объект настроек."""

    app: AppSettings
    database: DatabaseSettings
    max: MaxSettings
    yandex: YandexSettings
    knowledge_base: KnowledgeBaseSettings

    def validate(self) -> list[str]:
        """Список проблем конфигурации (пустой список — всё в порядке)."""
        problems: list[str] = []
        if not self.database.url:
            problems.append("DATABASE_URL не задан — работа с PostgreSQL невозможна.")
        if not self.max.is_configured:
            problems.append("MAX_BOT_TOKEN не задан — бот не сможет подключиться к MAX.")
        if self.yandex.provider.lower() == "yandex" and not self.yandex.is_configured:
            problems.append(
                "Для ASSISTANT_PROVIDER=yandex нужны YANDEX_API_KEY, YANDEX_FOLDER_ID "
                "и YANDEX_ASSISTANT_ID (иначе будет использован локальный поиск)."
            )
        return problems


def build_settings() -> Settings:
    """Собрать настройки из переменных окружения (после :func:`load_env`)."""
    return Settings(
        app=AppSettings(
            env=_get("APP_ENV", "development"),
            log_level=_get("LOG_LEVEL", "INFO").upper(),
            answer_max_chars=_get_int("ANSWER_MAX_CHARS", 3500),
            history_depth=_get_int("HISTORY_DEPTH", 8),
            admin_ids=_get_list("ADMIN_MAX_USER_IDS"),
        ),
        database=DatabaseSettings(
            url=_get("DATABASE_URL"),
            echo=_get_bool("DB_ECHO", False),
            pool_size=_get_int("DB_POOL_SIZE", 5),
            max_overflow=_get_int("DB_MAX_OVERFLOW", 10),
        ),
        max=MaxSettings(
            bot_token=_get("MAX_BOT_TOKEN"),
            api_base_url=_get("MAX_API_BASE_URL", "https://platform-api2.max.ru").rstrip("/"),
            request_timeout=_get_int("MAX_REQUEST_TIMEOUT", 30),
            poll_timeout=_get_int("MAX_POLL_TIMEOUT", 30),
            poll_limit=_get_int("MAX_POLL_LIMIT", 100),
            webhook_secret=_get("MAX_WEBHOOK_SECRET"),
            webhook_url=_get("MAX_WEBHOOK_URL"),
            ca_bundle=_get("MAX_CA_BUNDLE") or None,
            dry_run=_get_bool("MAX_DRY_RUN", False),
        ),
        yandex=YandexSettings(
            provider=_get("ASSISTANT_PROVIDER", "yandex"),
            api_key=_get("YANDEX_API_KEY"),
            folder_id=_get("YANDEX_FOLDER_ID"),
            assistant_id=_get("YANDEX_ASSISTANT_ID"),
            search_index_id=_get("YANDEX_SEARCH_INDEX_ID"),
            search_index_name=_get("YANDEX_SEARCH_INDEX_NAME", "hh-api-docs"),
            model_uri=_get("YANDEX_MODEL_URI", "gpt://yandexgpt/latest"),
            api_base_url=_get("YANDEX_API_BASE_URL", "https://llm.api.cloud.yandex.net").rstrip("/"),
            run_timeout=_get_int("YANDEX_RUN_TIMEOUT", 60),
            poll_interval=_get_float("YANDEX_POLL_INTERVAL", 1.0),
            top_k=_get_int("YANDEX_TOP_K", 5),
            fallback_to_local=_get_bool("YANDEX_FALLBACK_TO_LOCAL", True),
        ),
        knowledge_base=KnowledgeBaseSettings(
            repo=_get("HH_DOCS_REPO", "hhru/api"),
            ref=_get("HH_DOCS_REF", "master"),
            docs_path=_get("HH_DOCS_PATH", "docs"),
            local_dir=Path(_get("HH_DOCS_DIR", "data/hh_docs")).expanduser().resolve(),
            chunk_size=_get_int("KB_CHUNK_SIZE", 1500),
            chunk_overlap=_get_int("KB_CHUNK_OVERLAP", 200),
            min_chunk_size=_get_int("KB_MIN_CHUNK_SIZE", 120),
            max_docs=_get_int("KB_MAX_DOCS", 0),
            sync_on_start=_get_bool("KB_SYNC_ON_START", False),
            request_timeout=_get_int("KB_REQUEST_TIMEOUT", 30),
            concurrency=_get_int("KB_CONCURRENCY", 8),
        ),
    )


def setup_logging(level: str = "INFO") -> None:
    """Настроить базовое логирование приложения."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)-28s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def init_settings(env_file: str | os.PathLike[str] | None = None) -> Settings:
    """Полный цикл инициализации: ``load_env()`` → логирование → настройки."""
    load_env(env_file)
    settings = build_settings()
    setup_logging(settings.app.log_level)

    problems = settings.validate()
    if problems:
        for problem in problems:
            logger.warning("Конфигурация: %s", problem)

    logger.debug("Настройки БД: %s", settings.database.safe_url)
    return settings
