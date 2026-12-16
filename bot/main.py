"""Точка входа приложения: ``python -m bot.main <команда>``.

Команды:
    run    — webhook-сервер (production-режим, рекомендован MAX);
    poll   — long polling (разработка, не требует публичного HTTPS);
    sync   — обновить базу знаний из репозитория hhru/api;
    check  — проверить настройки и доступность сервисов;
    ask    — задать один вопрос из консоли (отладка ассистента).
"""

from __future__ import annotations

from bot.services.cli import main

if __name__ == "__main__":
    main()
