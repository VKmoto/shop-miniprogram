"""Подписанный черновик заказа для агентов (stateless, без хранения в БД).

Черновик содержит состав, покупателя и доставку. Он подписан HMAC-ключом
приложения, живёт 30 минут и не может быть подменён агентом: при создании
заказа цены и состав берутся из подписанного черновика, а не из запроса.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Optional

from shop.tenant_runtime import webhook_secret as active_webhook_secret

DRAFT_TTL_S = 30 * 60


def _key() -> bytes:
    secret = active_webhook_secret() or "agent-draft-dev-key"
    return hashlib.sha256(f"agent-draft:{secret}".encode("utf-8")).digest()


def sign_draft(payload: dict[str, Any]) -> str:
    body = {**payload, "exp": int(time.time()) + DRAFT_TTL_S}
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    data = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    mac = hmac.new(_key(), data.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    return f"{data}.{mac}"


def verify_draft(token: str) -> Optional[dict[str, Any]]:
    """Вернуть данные черновика или None (подпись/срок/формат)."""
    if not token or "." not in token:
        return None
    data, _, mac = token.rpartition(".")
    expected = hmac.new(_key(), data.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(mac, expected):
        return None
    try:
        padded = data + "=" * (-len(data) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    return payload
