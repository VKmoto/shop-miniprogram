"""Вход из браузера: подпись Telegram Login Widget и сеансовая cookie.

Алгоритм подписи виджета (документация Telegram):
    secret = SHA256(bot_token)
    hash   = HMAC_SHA256(secret, "ключ=значение\n…", ключи по алфавиту)
"""
from __future__ import annotations

import hashlib
import hmac
import time

from shop.kit import web_auth

TOKEN = "123456:TEST-bot-token"


def _sign(fields: dict, token: str = TOKEN) -> str:
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hashlib.sha256(token.encode()).digest()
    return hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()


def widget_payload(**over) -> dict:
    payload = {
        "id": 424242,
        "first_name": "Анна",
        "last_name": "Петрова",
        "username": "anna",
        "auth_date": int(time.time()),
    }
    payload.update(over)
    payload["hash"] = _sign(payload)
    return payload


def test_valid_widget_payload_accepted():
    data = web_auth.verify_widget(widget_payload(), TOKEN)
    assert data is not None
    assert data["id"] == 424242
    assert "hash" not in data  # hash не входит в проверяемую строку


def test_broken_signature_rejected():
    payload = widget_payload()
    payload["hash"] = "0" * 64
    assert web_auth.verify_widget(payload, TOKEN) is None


def test_tampered_field_rejected():
    payload = widget_payload()
    payload["id"] = 999  # подменили id после подписи
    assert web_auth.verify_widget(payload, TOKEN) is None


def test_other_bot_token_rejected():
    payload = widget_payload()
    assert web_auth.verify_widget(payload, "999:OTHER") is None


def test_stale_auth_date_rejected():
    old = widget_payload(auth_date=int(time.time()) - 3 * 24 * 3600)
    assert web_auth.verify_widget(old, TOKEN) is None


def test_empty_fields_are_ignored_in_signature():
    """Telegram не включает пустые поля — подпись с ними должна сходиться."""
    fields = {
        "id": 7, "first_name": "Иван", "auth_date": int(time.time()),
    }
    payload = dict(fields, last_name="", username=None,
                   hash=_sign(fields))
    data = web_auth.verify_widget(payload, TOKEN)
    assert data is not None and data["id"] == 7


# ------------------------------ сеансовая cookie
def test_session_roundtrip():
    token = web_auth.sign_session("secret", 42, "telegram")
    assert web_auth.read_session("secret", token) == (42, "telegram")


def test_session_rejects_other_secret():
    token = web_auth.sign_session("secret", 42, "telegram")
    assert web_auth.read_session("other", token) is None


def test_session_rejects_broken_token():
    assert web_auth.read_session("secret", "") is None
    assert web_auth.read_session("secret", "1.2.3") is None
    assert web_auth.read_session("secret", "42.telegram.abc.deadbeef") is None


def test_session_expires():
    past = time.time() - (web_auth.SESSION_TTL_S + 10)
    token = web_auth.sign_session("secret", 42, "telegram", now=past)
    assert web_auth.read_session("secret", token) is None


def test_session_tampered_account_id_rejected():
    token = web_auth.sign_session("secret", 42, "telegram")
    parts = token.split(".")
    parts[0] = "43"  # подменили аккаунт — подпись перестанет сходиться
    assert web_auth.read_session("secret", ".".join(parts)) is None
