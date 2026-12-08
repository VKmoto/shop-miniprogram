"""Сквозной вход из браузера: виджет → cookie → /api/me (реальные aiohttp+Postgres)."""
from __future__ import annotations

import hashlib
import hmac
import time

import pytest

from shop import config
from tests.test_api_integration import TEST_URL, OWNER, client  # noqa: F401 — фикстура

pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


def _widget(user_id: int, token: str | None = None) -> dict:
    token = token or config.TELEGRAM_BOT_TOKEN
    fields = {
        "id": user_id,
        "first_name": "Анна",
        "auth_date": int(time.time()),
    }
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hashlib.sha256(token.encode()).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return fields


async def test_web_auth_sets_cookie_and_me_works(client):
    r = await client.post("/api/web/auth", json={"payload": _widget(OWNER)})
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["ok"] is True and body["role"] == "owner"

    me = await client.get("/api/me")
    assert me.status == 200, await me.text()
    data = await me.json()
    assert data["role"] == "owner"


async def test_web_auth_rejects_bad_hash(client):
    payload = _widget(OWNER)
    payload["hash"] = "0" * 64
    r = await client.post("/api/web/auth", json={"payload": payload})
    assert r.status == 401
    # без cookie /api/me недоступен
    me = await client.get("/api/me")
    assert me.status == 401


async def test_web_logout_clears_session(client):
    await client.post("/api/web/auth", json={"payload": _widget(OWNER)})
    assert (await client.get("/api/me")).status == 200
    r = await client.post("/api/web/logout")
    assert r.status == 200
    assert (await client.get("/api/me")).status == 401


async def test_web_page_served(client):
    r = await client.get("/web/")
    assert r.status == 200
    html = await r.text()
    assert "assets/" in html


async def test_web_auth_makes_buyer_for_stranger(client):
    r = await client.post("/api/web/auth", json={"payload": _widget(1234567)})
    assert r.status == 200
    assert (await r.json())["role"] == "buyer"
