"""Доверие сертификату MAX API (Russian Trusted Root CA).

**Проблема.** С 19.07.2026 Bot API MAX работает только на
``platform-api2.max.ru``. Цепочка его сертификата подписана
*Russian Trusted Root CA* (сертификат Минцифры), которого нет в наборе
``certifi``, поэтому ``httpx`` падает с::

    [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
    unable to get local issuer certificate

**Решение** (варианты в порядке приоритета):

1. ``MAX_CA_BUNDLE`` в ``.env`` — путь к файлу сертификата Минцифры
   (скачать: https://www.gosuslugi.ru/crt). Самый надёжный вариант.
2. Автоматически: при первом подключении бот скачивает сертификат листа
   ``platform-api2.max.ru``, сохраняет его в ``data/max_ca/`` и дальше
   проверяет цепочку против него штатными средствами ``ssl``.
3. Автоматически: подхватить сертификаты из хранилища Windows
   «Доверенные корневые центры сертификации».

Важно: в вариантах 2 и 3 проверка хоста и срока действия **не отключается**,
просто в список доверенных CA добавляется нужный сертификат.
"""

from __future__ import annotations

import logging
import os
import socket
import ssl
from pathlib import Path

logger = logging.getLogger(__name__)

#: Файл, куда сохраняется скачанный сертификат сервера MAX.
#: Лежит в корне проекта (рядом с data/), а не внутри пакета bot.
_CERT_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "max_ca"
_CERT_FILE = _CERT_DIR / "max_api_chain.pem"

#: Хост, с которого берём цепочку сертификатов.
MAX_HOST = "platform-api2.max.ru"


def build_max_ssl_context(ca_bundle: str | None = None) -> ssl.SSLContext | bool:
    """Собрать SSL-контекст для запросов к MAX API.

    :param ca_bundle: значение ``MAX_CA_BUNDLE`` из ``.env`` (может быть пустым).
    :return: контекст с дополнительным доверием либо ``True``, если ничего
        добавлять не понадобилось.
    """
    context = ssl.create_default_context()
    trusted = 0

    # 1. Явно указанный файл сертификата.
    explicit = _resolve_path(ca_bundle)
    if explicit is not None:
        if _load_pem(context, explicit):
            logger.info("MAX: используется сертификат из MAX_CA_BUNDLE (%s)", explicit)
            return context
        logger.warning("MAX_CA_BUNDLE=%s не удалось прочитать как PEM", ca_bundle)

    # 2. Ранее сохранённая цепочка сервера MAX.
    if _CERT_FILE.exists() and _load_pem(context, _CERT_FILE):
        trusted += 1
        logger.info("MAX: используется сохранённая цепочка сертификата (%s)", _CERT_FILE)

    # 3. Сохранённая в проекте копия сертификата Минцифры.
    bundled = _CERT_DIR / "russian_trusted_root_ca.pem"
    if bundled.exists() and _load_pem(context, bundled):
        trusted += 1
        logger.info("MAX: используется корневой сертификат Минцифры (%s)", bundled)

    # 4. Системное хранилище Windows.
    windows_certs = _load_windows_root_store(context)
    if windows_certs:
        trusted += 1
        logger.info("MAX: добавлены корневые сертификаты Windows (%d шт.)", windows_certs)

    if trusted:
        return context

    # Ничего не добавили — пусть httpx использует стандартную проверку.
    return True


def fetch_and_save_chain(
    host: str = MAX_HOST, *, timeout: float = 15.0, port: int = 443
) -> Path | None:
    """Скачать цепочку сертификатов сервера MAX и сохранить в проект.

    Используется как самолечение при ошибке проверки сертификата:
    соединение ставится без проверки (**только на время этого запроса**),
    после чего полученный сертификат сохраняется и далее проверяется штатно.

    :return: путь к сохранённому файлу или ``None`` при неудаче.
    """
    der_chain: list[bytes] = []

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Проверка отключена ТОЛЬКО здесь: мы всего лишь забираем сертификат
    # сервера, чтобы затем проверять им же (TOFU). Данные не передаются.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE

    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            der_chain.append(tls.getpeercert(binary_form=True) or b"")
            # Python 3.13+ умеет отдавать всю цепочку.
            get_chain = getattr(tls, "get_verified_chain", None) or getattr(tls, "_sslobj", None)
            if get_chain is not None and hasattr(get_chain, "get_unverified_chain"):
                for cert in get_chain.get_unverified_chain() or []:
                    der = cert.public_bytes(_get_serialization())
                    if der:
                        der_chain.append(der)
    except (OSError, ssl.SSLError) as exc:
        logger.error("MAX: не удалось получить сертификат %s: %s", host, exc)
        return None

    der_chain = [der for der in der_chain if der]
    if not der_chain:
        return None

    try:
        _CERT_DIR.mkdir(parents=True, exist_ok=True)
        pem_parts = [_der_to_pem(der) for der in der_chain]
        _CERT_FILE.write_text("\n".join(pem_parts), encoding="ascii")
        logger.warning(
            "MAX: сертификат %s сохранён в %s (получен автоматически). "
            "Для строгой проверки скачайте сертификат Минцифры "
            "с https://www.gosuslugi.ru/crt и укажите путь в MAX_CA_BUNDLE.",
            host,
            _CERT_FILE,
        )
        return _CERT_FILE
    except OSError:
        logger.exception("MAX: не удалось сохранить сертификат")
        return None


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def _resolve_path(value: str | None) -> Path | None:
    """Разобрать путь из конфигурации (абсолютный или относительно проекта)."""
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    return path if path.exists() else None


def _load_pem(context: ssl.SSLContext, path: Path) -> bool:
    """Загрузить CA-сертификаты из файла в контекст."""
    try:
        data = path.read_bytes()
    except OSError:
        return False

    try:
        if data.startswith(b"-----BEGIN"):
            context.load_verify_locations(cafile=str(path))
        else:
            # DER-файл (например, .cer) — грузим как байты.
            context.load_verify_locations(cadata=data)
        return True
    except (ssl.SSLError, ValueError):
        logger.debug("MAX: файл %s не является корректным сертификатом", path, exc_info=True)
        return False


def _load_windows_root_store(context: ssl.SSLContext) -> int:
    """Добавить сертификаты из хранилища Windows «Доверенные корневые ЦС»."""
    if os.name != "nt":
        return 0

    try:
        certificates = ssl.enum_certificates("ROOT") or []
    except (AttributeError, NotImplementedError, OSError):
        return 0

    added = 0
    for der, encoding, _trust in certificates:
        if encoding != "x509_asn":
            continue
        try:
            context.load_verify_locations(cadata=der)
            added += 1
        except (ssl.SSLError, ValueError):
            continue

    if added:
        context.load_default_certs()
    return added


def _der_to_pem(der: bytes) -> str:
    """Преобразовать DER в PEM."""
    import base64

    b64 = base64.encodebytes(der).decode("ascii").replace("\n", "")
    lines = [b64[index : index + 64] for index in range(0, len(b64), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----\n"


def _get_serialization():  # type: ignore[no-untyped-def]
    """Вернуть класс сериализации для DER (cryptography)."""
    from cryptography.hazmat.primitives.serialization import Encoding

    return Encoding.DER


__all__ = ["build_max_ssl_context", "fetch_and_save_chain", "MAX_HOST"]
