"""Подписанные URL для приватных медиа (фото в чате).

Зачем: <img src> в мини-аппе НЕ шлёт заголовок X-Init-Data, поэтому обычная
авторизация initData к картинкам не применяется. А id сообщений — последовательные
BigInteger: без подписи их можно было бы перебирать (/api/chat/photo/1, /2, …) и
подглядывать чужие фото.

Решение: отдаём фото по HMAC-подписанному токену, привязанному к id сообщения и
платформе. Без секрета приложения токен не подделать и не подобрать. Ссылка
равнозначна короткоживущей ссылке мессенджера: знает URL — видит фото.
"""
from __future__ import annotations

import hashlib
import hmac

from shop.tenant_runtime import (
    max_bot_token,
    telegram_bot_token,
    webhook_secret as active_webhook_secret,
)


def _signing_key() -> bytes:
    """Стабильный секрет приложения: первый доступный токен/секрет.

    В проде всегда есть хотя бы TELEGRAM_BOT_TOKEN или MAX_BOT_TOKEN. Откат на
    WEBHOOK_SECRET, затем на константу — только чтобы не падать на стенде.
    """
    for cand in (telegram_bot_token(), max_bot_token(), active_webhook_secret()):
        if cand:
            return str(cand).encode("utf-8")
    return b"shop-miniprogram-chat-photo"


def _mac(payload: str) -> str:
    return hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def sign_photo_token(message_id: int, platform: str) -> str:
    return _mac(f"chat-photo:{message_id}:{platform}")


def verify_photo_token(message_id: int, platform: str, token: str) -> bool:
    """Проверить токен; сравнение постоянное по времени — не фильтрует по префиксу."""
    if not token:
        return False
    return hmac.compare_digest(sign_photo_token(message_id, platform), token)


def photo_url(message_id: int, platform: str) -> str:
    """Готовый src для <img>: путь + подписанный токен."""
    token = sign_photo_token(message_id, platform)
    return f"/api/chat/photo/{message_id}?p={platform}&t={token}"
