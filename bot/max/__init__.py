"""Модуль интеграции с мессенджером MAX (Bot API)."""

from bot.max.client import MaxApiError, MaxClient
from bot.max.models import (
    BotInfo,
    Callback,
    IncomingMessage,
    Update,
    UpdateType,
    parse_updates,
)

__all__ = [
    "BotInfo",
    "Callback",
    "IncomingMessage",
    "MaxApiError",
    "MaxClient",
    "Update",
    "UpdateType",
    "parse_updates",
]
