"""Скрипт первичной настройки PostgreSQL.

Создаёт базу данных и таблицы, если их ещё нет. Полезно при первом запуске
после установки PostgreSQL через pgAdmin.

Запуск::

    python -m scripts.init_db
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from bot.config import init_settings  # noqa: E402
from bot.db.session import init_database  # noqa: E402


def ensure_database(settings) -> None:  # type: ignore[no-untyped-def]
    """Создать базу, если её ещё нет (подключившись к служебной базе postgres)."""
    if settings.database.is_sqlite:
        print("[i] Используется SQLite — создавать базу не нужно")
        return

    url = make_url(settings.database.url)
    target = url.database
    if not target:
        raise SystemExit("В DATABASE_URL не указано имя базы данных")

    admin_url = url.set(database="postgres")
    from sqlalchemy import create_engine

    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": target}
            ).scalar()
            if exists:
                print(f"[+] База данных «{target}» уже существует")
                return
            connection.execute(text(f'CREATE DATABASE "{target}"'))
            print(f"[+] Создана база данных «{target}»")
    finally:
        engine.dispose()


def main() -> None:
    """Создать базу и таблицы."""
    settings = init_settings()
    ensure_database(settings)

    database = init_database(settings.database)
    try:
        print(f"[+] Таблицы созданы: {database.url}")
        tables = ", ".join(sorted(database.engine.dialect.get_table_names(database.engine.connect())))
        print(f"[i] Таблицы: {tables}")
    finally:
        database.dispose()


if __name__ == "__main__":
    main()
