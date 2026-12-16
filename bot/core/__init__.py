"""Общий модуль: соединение БД, ассистента и MAX в один механизм."""

from bot.core.app import Application
from bot.core.orchestrator import (
    BotService,
    IncomingContext,
    Reply,
    build_default_providers,
    format_sources,
)
from bot.core.router import Command, Router, detect_command

__all__ = [
    "Application",
    "BotService",
    "Command",
    "IncomingContext",
    "Reply",
    "Router",
    "build_default_providers",
    "detect_command",
    "format_sources",
]
