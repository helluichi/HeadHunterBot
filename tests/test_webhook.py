"""Тесты webhook-сервера MAX (FastAPI)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bot.config import Settings
from bot.web.app import create_app


@pytest.fixture()
def client(settings: Settings) -> TestClient:
    """Тестовый клиент FastAPI (startup-события выполняются)."""
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def test_health_endpoint(client: TestClient) -> None:
    """Эндпоинт /health отдаёт состояние сервиса."""
    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["primary_provider"] == "local"


def test_webhook_rejects_wrong_secret(client: TestClient) -> None:
    """Webhook без правильного секрета отклоняется."""
    response = client.post(
        "/webhook/max",
        json={"update_type": "message_created", "message": {}},
        headers={"X-Max-Bot-Api-Secret": "wrong"},
    )

    assert response.status_code == 403


def test_webhook_accepts_valid_event(client: TestClient) -> None:
    """Корректное событие принимается и отвечает 200 (обработка в фоне)."""
    response = client.post(
        "/webhook/max",
        json={
            "update_type": "message_created",
            "timestamp": 1,
            "message": {
                "sender": {"user_id": 42, "first_name": "Тест", "is_bot": False},
                "recipient": {"chat_id": 42, "chat_type": "dialog", "user_id": 42},
                "body": {"mid": "mid-1", "text": "/help"},
            },
        },
        headers={"X-Max-Bot-Api-Secret": "secret"},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_webhook_handles_invalid_json(client: TestClient) -> None:
    """Некорректный JSON не роняет сервер."""
    response = client.post(
        "/webhook/max",
        content=b"not-json",
        headers={"X-Max-Bot-Api-Secret": "secret", "Content-Type": "application/json"},
    )

    assert response.status_code == 400
