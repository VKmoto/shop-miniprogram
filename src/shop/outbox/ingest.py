"""Приём вебхуков в durable inbox + outbox (этап 3)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import WebhookInbox

from .repo import OutboxEvent, enqueue


def _canonical(raw: dict) -> str:
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash_update(raw: dict) -> str:
    return hashlib.sha256(_canonical(raw).encode("utf-8")).hexdigest()


def telegram_update_key(raw: dict) -> str:
    if raw.get("update_id") is not None:
        return f"update:{raw['update_id']}"
    message = raw.get("message") or raw.get("my_chat_member") or {}
    message = message.get("message") if isinstance(message, dict) and "message" in message else message
    if isinstance(message, dict) and message.get("message_id") is not None:
        chat = message.get("chat") or {}
        return f"message:{chat.get('id', '')}:{message.get('message_id')}"
    callback = raw.get("callback_query")
    if isinstance(callback, dict) and callback.get("id"):
        return f"callback:{callback['id']}"
    return f"sha:{_hash_update(raw)}"


def max_update_key(raw: dict) -> str:
    event = str(raw.get("update_type") or raw.get("event_type") or "")
    body = raw.get("message") if isinstance(raw.get("message"), dict) else {}
    body = body.get("body") if isinstance(body.get("body"), dict) else body
    mid = body.get("mid") or raw.get("mid") or raw.get("message_id")
    callback = raw.get("callback") if isinstance(raw.get("callback"), dict) else {}
    cb_id = callback.get("callback_id") or raw.get("callback_id")
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    user_id = user.get("user_id") or raw.get("user_id") or ""
    if event == "message_callback" and cb_id:
        return f"callback:{cb_id}"
    if mid:
        return f"message:{mid}"
    if event == "bot_started" and raw.get("timestamp"):
        return f"started:{user_id}:{raw['timestamp']}"
    return f"sha:{_hash_update(raw)}"


def update_key(platform: str, raw: dict) -> str:
    return max_update_key(raw) if platform == "max" else telegram_update_key(raw)


# Колонки update_key/dedupe_key — VARCHAR(128). У MAX callback_id длиннее 100
# символов, и ключ «webhook:max::callback:<id>» не влезал (DataError → вебхук
# 500 → кнопка «Мои заказы» молчала). Длинный ключ укорачиваем с хвостом-хэшем:
# префикс сохраняется (читаемость), хэш сохраняет уникальность.
_KEY_LIMIT = 128


def _fit_key(key: str, limit: int = _KEY_LIMIT) -> str:
    if len(key) <= limit:
        return key
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"{key[:limit - 17]}:{digest}"


async def ingest_webhook(
    session: AsyncSession,
    platform: str,
    raw: dict[str, Any],
    *,
    bot_id: str = "",
) -> Optional[int]:
    """Сохранить входящее обновление и событие outbox. None — дубль."""
    key = _fit_key(update_key(platform, raw))
    existing = await session.scalar(
        select(WebhookInbox.id).where(
            WebhookInbox.platform == platform,
            WebhookInbox.bot_id == bot_id,
            WebhookInbox.update_key == key,
        )
    )
    if existing is not None:
        return None
    inbox = WebhookInbox(
        platform=platform,
        bot_id=bot_id,
        update_key=key,
        payload=raw,
        status="received",
    )
    session.add(inbox)
    await session.flush()
    event = await enqueue(
        session,
        "webhook.update",
        {"platform": platform, "bot_id": bot_id, "update": raw, "inbox_id": int(inbox.id)},
        dedupe_key=_fit_key(f"webhook:{platform}:{bot_id}:{key}"),
    )
    inbox.outbox_id = int(event.id)
    await session.flush()
    return int(event.id)
