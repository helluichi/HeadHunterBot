"""Команды бота и определение сценария обработки сообщения."""

from __future__ import annotations

import logging
import re
import unicodedata
from enum import StrEnum

from bot.config import Settings

logger = logging.getLogger(__name__)


class Command(StrEnum):
    """Команды, которые понимает бот."""

    START = "/start"
    HELP = "/help"
    TOPICS = "/topics"
    ABOUT = "/about"
    RESET = "/reset"
    SOURCES = "/sources"
    STATS = "/stats"
    SYNC = "/sync"


#: Команды, доступные только администраторам (ADMIN_MAX_USER_IDS).
ADMIN_COMMANDS = frozenset({Command.STATS, Command.SYNC})

#: Описания команд — показываются пользователю в подсказке MAX при вводе «/».
#: Порядок важен: так они и отображаются в меню бота.
COMMAND_DESCRIPTIONS: dict[Command, tuple[str, str]] = {
    Command.START: ("start", "Начать работу, приветствие"),
    Command.HELP: ("help", "Справка: всё о командах и вопросах"),
    Command.TOPICS: ("topics", "О чём можно спросить"),
    Command.ABOUT: ("about", "О проекте и технологиях"),
    Command.SOURCES: ("sources", "Источники последнего ответа"),
    Command.RESET: ("reset", "Очистить историю диалога"),
    Command.STATS: ("stats", "Статистика бота (админ)"),
    Command.SYNC: ("sync", "Обновить базу знаний (админ)"),
}

#: Синонимы команд (латиница и кириллица, частые варианты написания).
_ALIASES: dict[str, Command] = {
    # латиница
    "start": Command.START,
    "help": Command.HELP,
    "topics": Command.TOPICS,
    "темы": Command.TOPICS,
    "about": Command.ABOUT,
    "reset": Command.RESET,
    "clear": Command.RESET,
    "sources": Command.SOURCES,
    "source": Command.SOURCES,
    "stats": Command.STATS,
    "sync": Command.SYNC,
    # кириллица
    "старт": Command.START,
    "начать": Command.START,
    "помощь": Command.HELP,
    "справка": Command.HELP,
    "хелп": Command.HELP,
    "о": Command.ABOUT,
    "сброс": Command.RESET,
    "очистить": Command.RESET,
    "источники": Command.SOURCES,
    "статистика": Command.STATS,
    "синхронизация": Command.SYNC,
}

#: Допустимые символы «слэша»: обычный /, обратный, полный (U+FF0F) и
#: разделитель U+2215 — пользователи вводят их в разных раскладках.
_SLASH_CHARS = "/\\\uff0f\u2215"

_COMMAND_RE = re.compile(r"^[" + re.escape(_SLASH_CHARS) + r"]\s*([\w\-]+)", re.UNICODE)


def normalize_command_name(text: str) -> str | None:
    """Привести ввод пользователя к имени команды без слэша.

    Учитываются: любые варианты слэша, пробелы после него, регистр,
    ``@упоминание`` бота (``/help@bot``), fullwidth-символы и кириллица.

    :return: имя команды в нижнем регистре или ``None``, если это не команда.
    """
    if not text:
        return None

    # NFKC превращает ｆｕｌｌｗｉｄｔｈ-символы в обычные.
    stripped = unicodedata.normalize("NFKC", text).strip()
    if not stripped or stripped[0] not in _SLASH_CHARS:
        return None

    match = _COMMAND_RE.match(stripped)
    if not match:
        return None

    name = match.group(1).lower()
    # Отбрасываем @mention: /help@my_bot -> help
    name = name.split("@", 1)[0]
    return name or None


def detect_command(text: str) -> Command | None:
    """Определить команду в начале сообщения.

    Поддерживаются варианты ``/help``, ``/help@bot``, ``/ help``, ``／help``
    и кириллические синонимы (``/помощь``).
    """
    name = normalize_command_name(text)
    if name is None:
        return None
    return _ALIASES.get(name)


def commands_for_registration() -> list[dict[str, str]]:
    """Список команд для ``PATCH /me/commands`` (меню «/» в MAX)."""
    return [
        {"name": name, "description": description}
        for name, description in COMMAND_DESCRIPTIONS.values()
    ]


class Router:
    """Решает, как обработать сообщение и кому доступна команда."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def is_admin(self, user_id: int) -> bool:
        """Является ли пользователь администратором бота."""
        return str(user_id) in {str(item) for item in self._settings.app.admin_ids}

    def detect(self, text: str) -> Command | None:
        """Определить команду сообщения."""
        return detect_command(text)

    def allows(self, command: Command, user_id: int) -> bool:
        """Проверить права на выполнение команды."""
        if command in ADMIN_COMMANDS:
            return self.is_admin(user_id)
        return True


__all__ = [
    "ADMIN_COMMANDS",
    "COMMAND_DESCRIPTIONS",
    "Command",
    "Router",
    "commands_for_registration",
    "detect_command",
    "normalize_command_name",
]
