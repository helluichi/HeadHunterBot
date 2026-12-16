"""Асинхронный HTTP-клиент MAX Bot API.

Реализует всё, что нужно боту: long polling, отправку сообщений,
подписку на webhook и служебные действия. Зависимость — только ``httpx``.

Документация: https://dev.max.ru/docs-api
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from typing import Any

import httpx

from bot.config import MaxSettings
from bot.max.models import (
    BotInfo,
    IncomingMessage,
    Recipient,
    Update,
    User,
    parse_updates,
)
from bot.max.tls import build_max_ssl_context, fetch_and_save_chain

logger = logging.getLogger(__name__)

#: Ограничение MAX на длину одного сообщения — 4000 символов.
MAX_MESSAGE_LENGTH = 4000


def _is_cert_error(exc: BaseException) -> bool:
    """Похоже ли исключение на ошибку проверки TLS-сертификата."""
    text = f"{exc}".lower()
    return "certificate" in text and ("verify" in text or "иссuer" in text or "issuer" in text)


def _cert_error_message(ca_bundle: str | None, exc: BaseException) -> str:
    """Понятное сообщение об ошибке сертификата с инструкцией."""
    if ca_bundle:
        return (
            f"MAX: сертификат не принят ({exc}). Проверьте, что MAX_CA_BUNDLE "
            "указывает на russian_trusted_root_ca_pem.crt с https://www.gosuslugi.ru/crt"
        )
    return (
        f"MAX: ошибка проверки сертификата ({exc}). "
        "Скачайте сертификат Минцифры на https://www.gosuslugi.ru/crt "
        "и укажите путь к файлу в MAX_CA_BUNDLE."
    )


class MaxApiError(RuntimeError):
    """Ошибка при вызове MAX Bot API."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class MaxClient:
    """Клиент Bot API MAX.

    Авторизация — заголовок ``Authorization: <token>`` (без префикса Bearer).
    Базовый адрес — ``https://platform-api2.max.ru``.
    """

    def __init__(self, settings: MaxSettings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._own_client = client is None
        self._client = client or self._build_client()

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    def _build_client(self) -> httpx.AsyncClient:
        headers = {"Content-Type": "application/json"}
        if self._settings.bot_token:
            headers["Authorization"] = self._settings.bot_token

        return httpx.AsyncClient(
            base_url=self._settings.api_base_url,
            headers=headers,
            timeout=httpx.Timeout(self._settings.request_timeout, connect=15.0),
            verify=build_max_ssl_context(self._settings.ca_bundle),
        )

    async def _retry_after_cert_error(self) -> bool:
        """Пересоздать клиент, скачав сертификат MAX API (однократное самолечение).

        Вызывается, если первое соединение упало с ``CERTIFICATE_VERIFY_FAILED``:
        скачиваем цепочку сертификатов ``platform-api2.max.ru``, сохраняем её
        в проект и пробуем снова — уже со штатной проверкой по этому файлу.
        """
        if not self._own_client:
            return False  # клиент передан извне (тесты) — не трогаем

        chain = await asyncio.to_thread(fetch_and_save_chain)
        if chain is None:
            return False

        await self._client.aclose()
        self._client = self._build_client()
        logger.info("MAX: SSL-контекст обновлён после получения сертификата")
        return True

    async def close(self) -> None:
        """Закрыть HTTP-клиент."""
        if self._own_client:
            await self._client.aclose()

    async def __aenter__(self) -> MaxClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        """Выполнить запрос и превратить ошибки MAX в :class:`MaxApiError`."""
        headers: dict[str, str] = {}
        if self._settings.bot_token:
            # MAX ожидает «сырой» токен без префикса Bearer.
            headers["Authorization"] = self._settings.bot_token

        try:
            response = await self._client.request(
                method,
                path,
                params=params,
                json=json,
                headers=headers or None,
                timeout=timeout,
            )
        except httpx.ConnectError as exc:
            # SSL: chain signed by Russian Trusted Root CA is not in certifi.
            # Try the one-shot self-heal (download the server certificate) once.
            if _is_cert_error(exc) and await self._retry_after_cert_error():
                try:
                    response = await self._client.request(
                        method,
                        path,
                        params=params,
                        json=json,
                        headers=headers or None,
                        timeout=timeout,
                    )
                except httpx.HTTPError as retry_exc:
                    raise MaxApiError(
                        _cert_error_message(self._settings.ca_bundle, retry_exc)
                        if _is_cert_error(retry_exc)
                        else f"Сетевая ошибка при обращении к MAX: {retry_exc}"
                    ) from retry_exc
            else:
                raise MaxApiError(
                    _cert_error_message(self._settings.ca_bundle, exc)
                    if _is_cert_error(exc)
                    else f"Сетевая ошибка при обращении к MAX: {exc}"
                ) from exc
        except httpx.HTTPError as exc:
            raise MaxApiError(
                _cert_error_message(self._settings.ca_bundle, exc)
                if _is_cert_error(exc)
                else f"Сетевая ошибка при обращении к MAX: {exc}"
            ) from exc

        if response.status_code >= 400:
            code, message = _extract_error(response)
            raise MaxApiError(
                f"MAX API {method} {path} → HTTP {response.status_code}: {message}",
                status_code=response.status_code,
                code=code,
            )

        try:
            payload = response.json()
        except ValueError:
            return response

        # Часть методов возвращает 200 с «success: false» в теле.
        if isinstance(payload, dict) and payload.get("success") is False:
            raise MaxApiError(
                f"MAX API {method} {path}: {payload.get('message')}",
                status_code=response.status_code,
                code=payload.get("code"),
            )
        return response

    # ------------------------------------------------------------------
    # Бот
    # ------------------------------------------------------------------
    async def get_me(self) -> BotInfo:
        """``GET /me`` — проверить токен и получить имя бота."""
        data = (await self._request("GET", "/me")).json()
        return BotInfo(
            user_id=int(data.get("user_id", 0)),
            name=str(data.get("name") or data.get("first_name") or "bot"),
            username=data.get("username"),
            is_bot=bool(data.get("is_bot", True)),
        )

    async def set_commands(self, commands: list[dict[str, str]]) -> list[dict[str, str]]:
        """``PATCH /me/commands`` — зарегистрировать команды бота в MAX.

        Без этого метода команды **не появляются** в подсказке при вводе «/»
        и не отображаются в меню диалога с ботом.

        :param commands: список ``{"name": "help", "description": "..."}``
            (имя без слэша, до 64 символов; максимум 32 команды).
        :return: команды, подтверждённые сервером.
        """
        # Пустой список стирает все команды — защищаемся от случайной очистки.
        if not commands:
            logger.warning("Пропускаю регистрацию команд: список пуст")
            return []

        data = (await self._request("PATCH", "/me/commands", json={"commands": commands})).json()
        registered = list(data.get("commands") or [])
        logger.info("Команды бота зарегистрированы в MAX: %d", len(registered))
        return registered

    async def get_commands(self) -> list[dict[str, str]]:
        """Текущие команды бота (из ответа ``PATCH``/``GET`` не всегда есть — через ``GET /me``)."""
        data = (await self._request("GET", "/me")).json()
        return list(data.get("commands") or [])

    # ------------------------------------------------------------------
    # Обновления (long polling)
    # ------------------------------------------------------------------
    async def get_updates(
        self,
        *,
        marker: int | None = None,
        limit: int | None = None,
        timeout: int | None = None,
    ) -> tuple[list[Update], int | None]:
        """``GET /updates`` — получить пачку событий и метку следующей страницы.

        :return: (обновления, marker для следующего запроса).
        """
        poll_timeout = timeout if timeout is not None else self._settings.poll_timeout
        params: dict[str, Any] = {
            "limit": limit or self._settings.poll_limit,
            "timeout": poll_timeout,
        }
        if marker is not None:
            params["marker"] = marker

        # HTTP-таймаут должен быть заметно больше long-poll таймаута.
        response = await self._request(
            "GET", "/updates", params=params, timeout=float(poll_timeout) + 15.0
        )

        try:
            data = response.json()
        except ValueError:
            logger.warning("MAX вернул не-JSON в ответ на /updates")
            return [], marker

        updates = parse_updates(data.get("updates"))
        next_marker = data.get("marker", marker)
        return updates, next_marker

    # ------------------------------------------------------------------
    # Отправка сообщений
    # ------------------------------------------------------------------
    async def send_message(
        self,
        recipient: Recipient,
        text: str,
        *,
        keyboard: list[list[dict[str, Any]]] | None = None,
        disable_link_preview: bool = True,
    ) -> bool:
        """``POST /messages`` — отправить текст, разбив его при необходимости."""
        parts = split_message(text)
        success = True

        for index, part in enumerate(parts):
            payload: dict[str, Any] = {"text": part}
            # Клавиатуру прикрепляем только к последней части ответа.
            if keyboard and index == len(parts) - 1:
                payload["attachments"] = [
                    {"type": "inline_keyboard", "payload": {"buttons": keyboard}}
                ]
            try:
                await self._request(
                    "POST",
                    "/messages",
                    params={**recipient.query_params(), "disable_link_preview": disable_link_preview},
                    json=payload,
                )
            except MaxApiError:
                logger.exception("Не удалось отправить сообщение в MAX")
                success = False

            if index < len(parts) - 1:
                # MAX разрешает не более 2 сообщений в секунду в один чат.
                await asyncio.sleep(0.55)

        return success

    async def reply(self, incoming: IncomingMessage, text: str, **kwargs: Any) -> bool:
        """Ответить на входящее сообщение в тот же чат."""
        return await self.send_message(incoming.recipient, text, **kwargs)

    async def send_to_user(self, user_id: int, text: str, **kwargs: Any) -> bool:
        """Отправить сообщение пользователю в личный диалог."""
        return await self.send_message(Recipient(user_id=user_id, chat_type="dialog"), text, **kwargs)

    async def send_typing(self, recipient: Recipient) -> None:
        """``POST /chats/{chatId}/actions`` — показать «бот печатает…»."""
        target = recipient.chat_id or recipient.user_id
        if target is None:
            return
        try:
            await self._request(
                "POST",
                f"/chats/{target}/actions",
                json={"action": "typing_on"},
            )
        except MaxApiError:
            # Действие необязательное — ошибку только логируем.
            logger.debug("Не удалось отправить действие typing_on", exc_info=True)

    async def answer_callback(self, callback_id: str, *, notification: str | None = None) -> None:
        """``POST /answers`` — ответить на нажатие кнопки."""
        params: dict[str, Any] = {"callback_id": callback_id}
        body: dict[str, Any] | None = None
        if notification:
            body = {"message": {"text": notification}}
        try:
            await self._request("POST", "/answers", params=params, json=body)
        except MaxApiError:
            logger.debug("Не удалось ответить на callback %s", callback_id, exc_info=True)

    # ------------------------------------------------------------------
    # Webhook
    # ------------------------------------------------------------------
    async def subscribe_webhook(self, url: str, secret: str, update_types: list[str]) -> None:
        """``POST /subscriptions`` — подписать бота на события по HTTPS."""
        await self._request(
            "POST",
            "/subscriptions",
            json={"url": url, "secret": secret, "update_types": update_types},
        )
        logger.info("Webhook подписан: %s", url)

    async def unsubscribe_webhook(self, url: str) -> None:
        """``DELETE /subscriptions?url=...`` — отписать webhook."""
        await self._request("DELETE", "/subscriptions", params={"url": url})
        logger.info("Webhook отписан: %s", url)

    async def list_subscriptions(self) -> list[dict[str, Any]]:
        """``GET /subscriptions`` — список активных подписок."""
        data = (await self._request("GET", "/subscriptions")).json()
        return list(data.get("subscriptions") or [])


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def _build_ssl_context(ca_bundle: str | None) -> ssl.SSLContext | bool:
    """Контекст TLS с корневым сертификатом Минцифры (если он задан)."""
    if not ca_bundle:
        return True
    try:
        context = ssl.create_default_context()
        context.load_verify_locations(ca_bundle)
        return context
    except OSError:
        logger.exception("Не удалось загрузить сертификат MAX_CA_BUNDLE=%s", ca_bundle)
        return True


def _extract_error(response: httpx.Response) -> tuple[str | None, str]:
    """Достать код и текст ошибки из ответа MAX."""
    try:
        data = response.json()
    except ValueError:
        return None, response.text[:300]
    if isinstance(data, dict):
        return data.get("code"), str(data.get("message") or response.text[:300])
    return None, str(data)[:300]


def split_message(text: str, limit: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Разбить длинный ответ на части, не разрывая слова и блоки кода.

    MAX принимает не более 4000 символов в одном сообщении.
    """
    text = (text or "").strip()
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]

    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        # Предпочитаем границу абзаца, затем строки, затем слова.
        cut = window.rfind("\n\n")
        if cut < limit // 2:
            cut = window.rfind("\n")
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        parts.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()

    if remaining:
        parts.append(remaining)
    return parts


def user_from_update_payload(payload: dict[str, Any] | None) -> User | None:
    """Разобрать пользователя из произвольного payload MAX."""
    return User.from_payload(payload)
