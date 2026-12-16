"""Модуль интеграции с базой данных (PostgreSQL + SQLAlchemy 2.x).

Почему SQLAlchemy: требование практики; даёт ORM-модели, миграции, пул
соединений и работу с PostgreSQL через драйвер `psycopg` без ручного SQL.
"""

from bot.db.models import (
    Base,
    Dialog,
    KbChunk,
    KbDocument,
    KbSyncRun,
    Message,
    MessageRole,
    SyncStatus,
    User,
)
from bot.db.session import Database, get_database, init_database

__all__ = [
    "Base",
    "Database",
    "Dialog",
    "KbChunk",
    "KbDocument",
    "KbSyncRun",
    "Message",
    "MessageRole",
    "SyncStatus",
    "User",
    "get_database",
    "init_database",
]
