"""Подключение к базе данных и управление сессиями SQLAlchemy."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from bot.config import DatabaseSettings
from bot.db.models import Base

logger = logging.getLogger(__name__)


class Database:
    """Обёртка над SQLAlchemy Engine: подключение, сессии, создание схемы."""

    def __init__(self, settings: DatabaseSettings) -> None:
        self._settings = settings
        self._engine: Engine | None = None
        self._session_factory: sessionmaker[Session] | None = None

    # ------------------------------------------------------------------
    # Свойства
    # ------------------------------------------------------------------
    @property
    def engine(self) -> Engine:
        if self._engine is None:
            raise RuntimeError("База данных не инициализирована: вызовите init_database()")
        return self._engine

    @property
    def url(self) -> str:
        return self._settings.safe_url

    # ------------------------------------------------------------------
    # Инициализация
    # ------------------------------------------------------------------
    def connect(self) -> Engine:
        """Создать движок и проверить соединение."""
        if not self._settings.url:
            raise RuntimeError(
                "Не задан DATABASE_URL. Укажите строку подключения к PostgreSQL в .env"
            )

        # Для SQLite (тесты, демонстрация без PostgreSQL) создаём папку файла.
        if self._settings.is_sqlite:
            self._ensure_sqlite_directory()

        kwargs: dict[str, object] = {
            "echo": self._settings.echo,
            "pool_pre_ping": True,
            "future": True,
        }
        if not self._settings.is_sqlite:
            kwargs["pool_size"] = self._settings.pool_size
            kwargs["max_overflow"] = self._settings.max_overflow

        self._engine = create_engine(self._settings.url, **kwargs)
        self._session_factory = sessionmaker(
            bind=self._engine, expire_on_commit=False, autoflush=False
        )

        with self._engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        logger.info("Подключение к БД установлено: %s", self._settings.safe_url)
        return self._engine

    def _ensure_sqlite_directory(self) -> None:
        """Создать каталог для файла SQLite, если его ещё нет."""
        raw = self._settings.url.split("///", 1)[-1]
        if not raw or raw == ":memory:":
            return
        Path(raw).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    def create_all(self) -> None:
        """Создать недостающие таблицы (для практики достаточно вместо миграций)."""
        Base.metadata.create_all(self.engine)
        logger.info("Схема БД проверена/создана")

    def drop_all(self) -> None:
        """Удалить все таблицы (используется в тестах)."""
        Base.metadata.drop_all(self.engine)

    def dispose(self) -> None:
        """Закрыть пул соединений."""
        if self._engine is not None:
            self._engine.dispose()
            logger.info("Соединения с БД закрыты")
            self._engine = None
            self._session_factory = None

    # ------------------------------------------------------------------
    # Сессии
    # ------------------------------------------------------------------
    def session(self) -> Session:
        """Создать новую сессию (вызывающий закрывает её сам)."""
        if self._session_factory is None:
            raise RuntimeError("База данных не инициализирована: вызовите init_database()")
        return self._session_factory()

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Сессия с автоматическим commit/rollback."""
        session = self.session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def healthcheck(self) -> bool:
        """Проверить, что БД доступна (для /health эндпоинта)."""
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:  # pragma: no cover - зависит от окружения
            logger.exception("Проверка доступности БД не прошла")
            return False


# ---------------------------------------------------------------------------
# Глобальный экземпляр (инициализируется в main)
# ---------------------------------------------------------------------------
_database: Database | None = None


def init_database(settings: DatabaseSettings, *, create_tables: bool = True) -> Database:
    """Инициализировать глобальный объект БД."""
    global _database
    database = Database(settings)
    database.connect()
    if create_tables:
        database.create_all()
    _database = database
    return database


def get_database() -> Database:
    """Получить инициализированный объект БД."""
    if _database is None:
        raise RuntimeError("База данных не инициализирована: вызовите init_database()")
    return _database
