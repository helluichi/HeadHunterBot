"""Webhook-сервер MAX (production-режим).

MAX присылает события POST-запросом на HTTPS-адрес (порт 443).
Сервер обязан ответить 200 не позднее 30 секунд, поэтому обработка
запускается в фоне, а ответ отдаётся сразу.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from bot.config import Settings
from bot.core.app import Application
from bot.max.models import UpdateType, parse_update

logger = logging.getLogger(__name__)

#: Типы событий MAX, на которые подписывается бот.
SUBSCRIBED_UPDATE_TYPES = [
    "message_created",
    "message_callback",
    "bot_started",
    "bot_stopped",
    "bot_added",
    "bot_removed",
    "dialog_cleared",
    "dialog_removed",
]


def create_app(settings: Settings, application: Application | None = None) -> FastAPI:
    """Собрать FastAPI-приложение для приёма webhook-событий MAX."""
    app_state = application or Application(settings)
    api = FastAPI(title="HH API Assistant Bot (MAX)", version="1.0.0")

    @api.on_event("startup")
    async def _startup() -> None:
        """Подписать бота на события и при необходимости обновить базу знаний."""
        app_state.start()

        if settings.max.dry_run:
            logger.warning("MAX_DRY_RUN=true: подписка на webhook не выполняется")
        else:
            # Регистрируем команды — иначе в меню «/» их не будет.
            await app_state.register_commands()
            if settings.max.webhook_url:
                try:
                    await app_state.max_client.subscribe_webhook(
                        settings.max.webhook_url,
                        settings.max.webhook_secret,
                        SUBSCRIBED_UPDATE_TYPES,
                    )
                except Exception:  # noqa: BLE001 - сервер должен подняться в любом случае
                    logger.exception("Не удалось подписаться на webhook")

        if settings.knowledge_base.sync_on_start:
            await app_state.sync_knowledge_base()

    @api.on_event("shutdown")
    async def _shutdown() -> None:
        await app_state.close()

    @api.get("/health")
    async def health() -> dict[str, Any]:
        """Проверка живости сервиса (для мониторинга)."""
        return {
            "status": "ok",
            "database": app_state.database.healthcheck(),
            "primary_provider": app_state.service.providers[0].name,
            "fallback_provider": app_state.service.providers[1].name,
        }

    @api.post("/webhook/max")
    async def webhook(request: Request) -> JSONResponse:
        """Принять событие MAX и обработать его в фоне."""
        if settings.max.webhook_secret:
            provided = request.headers.get("X-Max-Bot-Api-Secret")
            if provided != settings.max.webhook_secret:
                logger.warning("Webhook отклонён: неверный секрет подписки")
                return JSONResponse({"ok": False}, status_code=403)

        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"ok": False, "error": "invalid json"}, status_code=400)

        if not isinstance(payload, dict):
            return JSONResponse({"ok": False, "error": "invalid payload"}, status_code=400)

        update = parse_update(payload)
        if update.update_type is UpdateType.UNKNOWN:
            return JSONResponse({"ok": True})

        task = asyncio.create_task(app_state.handle_update(update))
        app_state.track_task(task)
        return JSONResponse({"ok": True})

    return api


__all__ = ["SUBSCRIBED_UPDATE_TYPES", "create_app"]
