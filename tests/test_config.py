"""Тесты конфигурации и загрузки .env-файла (функция load_env)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from bot.config import build_settings, load_env


def test_load_env_reads_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """load_env() читает переменные из .env и кладёт их в окружение."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MAX_BOT_TOKEN=token-from-file\nDATABASE_URL=postgresql+psycopg://u:p@localhost:5432/db\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("MAX_BOT_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    values = load_env(env_file, override=True)

    assert values["MAX_BOT_TOKEN"] == "token-from-file"
    assert os.environ["MAX_BOT_TOKEN"] == "token-from-file"


def test_load_env_missing_file_is_soft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Без .env приложение не падает — только предупреждение."""
    from bot import config

    monkeypatch.setattr(config, "DEFAULT_ENV_FILE", tmp_path / "absent.env")
    assert load_env(None) == {}


def test_load_env_explicit_missing_file_raises(tmp_path: Path) -> None:
    """Явно указанный несуществующий файл — ошибка."""
    with pytest.raises(FileNotFoundError):
        load_env(tmp_path / "absent.env")


def test_build_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """build_settings() подставляет разумные значения по умолчанию."""
    for name in ("MAX_API_BASE_URL", "ASSISTANT_PROVIDER", "HH_DOCS_REPO", "ANSWER_MAX_CHARS"):
        monkeypatch.delenv(name, raising=False)

    settings = build_settings()

    assert settings.max.api_base_url == "https://platform-api2.max.ru"
    assert settings.yandex.provider == "yandex"
    assert settings.knowledge_base.repo == "hhru/api"
    assert settings.app.answer_max_chars == 3500


def test_database_safe_url_hides_password() -> None:
    """В логах пароль от БД не светится."""
    from bot.config import DatabaseSettings

    settings = DatabaseSettings(url="postgresql+psycopg://user:secret@localhost:5432/db")
    assert "secret" not in settings.safe_url
    assert "user" in settings.safe_url


def test_validate_reports_missing_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Валидация сообщает об отсутствующих обязательных ключах."""
    for name in ("DATABASE_URL", "MAX_BOT_TOKEN", "YANDEX_API_KEY", "YANDEX_ASSISTANT_ID"):
        monkeypatch.delenv(name, raising=False)

    problems = build_settings().validate()

    assert any("DATABASE_URL" in item for item in problems)
    assert any("MAX_BOT_TOKEN" in item for item in problems)
