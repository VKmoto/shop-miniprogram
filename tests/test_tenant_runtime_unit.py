"""Unit-тесты tenant-контекста, кэшей и bot-настроек без сети и БД."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from shop import config
from shop.api import cache as api_cache
from shop.bot import notify as bot_notify
from shop.kit.webhook_secret import verify_max_request, verify_telegram_request
from shop.messengers.telegram import normalize_telegram_update
from shop.services import agent_events
from shop.tenant_runtime import (
    TenantContext,
    TenantDatabaseRouter,
    current_tenant,
    feature_enabled,
    max_bot_token,
    max_owner_id,
    reset_current_tenant,
    set_current_tenant,
    telegram_bot_token,
    telegram_owner_id,
    tenant_cache_key,
    tenant_scope,
    webhook_secret,
    webhook_url,
)


class FakeDB:
    def __init__(self, name: str) -> None:
        self.name = name
        self.opened = 0

    @asynccontextmanager
    async def session(self):
        self.opened += 1
        yield self.name


def _ctx(**kwargs) -> TenantContext:
    data = dict(
        tenant_id="id-1",
        slug="linda",
        name="Linda",
        primary_host="linda.aikeybot.ru",
        database=FakeDB("tenant"),
        telegram_token="tg-tenant-token",
        telegram_owner_id="42",
        max_token="max-tenant-token",
        max_owner_id="7",
        webhook_secrets={"telegram": "tg-secret", "max": "max-secret"},
        features={"agent_api": True},
    )
    data.update(kwargs)
    return TenantContext(**data)


def test_legacy_fallback_without_context():
    assert current_tenant() is None
    assert telegram_bot_token() == config.TELEGRAM_BOT_TOKEN
    assert max_bot_token() == config.MAX_BOT_TOKEN
    assert telegram_owner_id() == config.TELEGRAM_OWNER_ID
    assert max_owner_id() == config.MAX_OWNER_ID
    assert webhook_url() == config.WEBHOOK_URL.rstrip("/")
    assert webhook_secret() == config.WEBHOOK_SECRET
    assert feature_enabled("agent_api") is True
    assert tenant_cache_key("x") == "x"


def test_tenant_context_overrides_settings():
    ctx = _ctx()
    token = set_current_tenant(ctx)
    try:
        assert telegram_bot_token() == "tg-tenant-token"
        assert max_bot_token() == "max-tenant-token"
        assert telegram_owner_id() == 42
        assert max_owner_id() == 7
        assert webhook_url() == "https://linda.aikeybot.ru"
        assert webhook_secret("telegram") == "tg-secret"
        assert webhook_secret("max") == "max-secret"
        assert feature_enabled("agent_api") is True
        assert feature_enabled("unknown") is False
        assert tenant_cache_key("catalog") == "linda:catalog"
    finally:
        reset_current_tenant(token)
    assert current_tenant() is None


async def test_tenant_scope_is_context_manager():
    ctx = _ctx()
    async with tenant_scope(ctx):
        assert current_tenant() is ctx
    assert current_tenant() is None


async def test_db_router_uses_context_database():
    legacy = FakeDB("legacy")
    tenant = FakeDB("tenant")
    router = TenantDatabaseRouter(legacy)
    async with router.session() as name:
        assert name == "legacy"
    async with tenant_scope(_ctx(database=tenant)):
        async with router.session() as name:
            assert name == "tenant"
    assert tenant.opened == 1
    assert legacy.opened == 1


async def test_agent_events_isolated_by_tenant():
    agent_events.reset()
    q = None
    async with tenant_scope(_ctx(slug="a")):
        q = agent_events.subscribe(1)
    async with tenant_scope(_ctx(slug="b")):
        agent_events.publish(1, {"type": "foreign"})
    async with tenant_scope(_ctx(slug="a")):
        agent_events.publish(1, {"type": "native"})
        event = q.get_nowait()
        assert event["type"] == "native"
        assert q.empty()
        agent_events.unsubscribe(1, q)
    agent_events.reset()


def test_webhook_secret_uses_tenant_context(monkeypatch):
    from types import SimpleNamespace

    class Req:
        def __init__(self, headers):
            self.headers = headers
            self.remote = "127.0.0.1"

    token = set_current_tenant(_ctx())
    try:
        req = Req({"X-Telegram-Bot-Api-Secret-Token": "tg-secret"})
        assert verify_telegram_request(req) is True
        assert verify_telegram_request(Req({"X-Telegram-Bot-Api-Secret-Token": "wrong"})) is False
        # MAX принимает свой секрет; алфавит MAX-версии тоже может совпасть.
        max_req = Req({"X-Max-Bot-Api-Secret": "max-secret"})
        assert verify_max_request(max_req) is True
        assert verify_max_request(Req({"X-Max-Bot-Api-Secret": "wrong"})) is False
    finally:
        reset_current_tenant(token)


def test_normalize_telegram_update_owner_from_tenant_context():
    raw = {
        "message": {
            "message_id": 10,
            "from": {"id": 42, "first_name": "Owner"},
            "chat": {"id": 42, "type": "private"},
            "text": "hi",
        }
    }
    token = set_current_tenant(_ctx())
    try:
        upd = normalize_telegram_update(raw)
        assert upd is not None
        assert upd.is_owner is True
    finally:
        reset_current_tenant(token)


def test_owner_chat_id_uses_tenant_owner():
    token = set_current_tenant(_ctx())
    try:
        assert bot_notify.owner_chat_id("telegram") == "42"
        assert bot_notify.owner_chat_id("max") == "u:7"
    finally:
        reset_current_tenant(token)


async def test_middleware_sets_context_and_404_unknown_host():
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from shop.control.crypto import generate_master_key
    from shop.control.runtime import TenantRuntime

    runtime = TenantRuntime(object(), control_db=object(), master_key=generate_master_key())
    ctx = _ctx()

    async def fake_resolve_host(host: str):
        return ctx if host == "linda.aikeybot.ru" else None

    runtime.resolve_host = fake_resolve_host  # type: ignore[method-assign]
    app = web.Application(middlewares=[runtime.make_middleware()])

    async def ping(request):
        tenant = current_tenant()
        return web.json_response({"slug": tenant.slug if tenant else None})

    app.router.add_get("/api/ping", ping)
    app.router.add_get("/", lambda _r: web.Response(text="ok"))
    async with TestClient(TestServer(app)) as client:
        r = await client.get("/api/ping", headers={"Host": "linda.aikeybot.ru"})
        assert r.status == 200
        assert (await r.json())["slug"] == "linda"
        r = await client.get("/api/ping", headers={"Host": "unknown.aikeybot.ru"})
        assert r.status == 404
        r = await client.get("/", headers={"Host": "127.0.0.1:8080"})
        assert r.status == 200


def test_cache_tenant_key_isolation():
    # Ключи кэша API формируются через tenant_cache_key; проверим базовый контракт.
    token_a = set_current_tenant(_ctx(slug="a"))
    try:
        key_a = tenant_cache_key("catalog:1")
    finally:
        reset_current_tenant(token_a)
    token_b = set_current_tenant(_ctx(slug="b"))
    try:
        key_b = tenant_cache_key("catalog:1")
    finally:
        reset_current_tenant(token_b)
    assert key_a == "a:catalog:1"
    assert key_b == "b:catalog:1"
    assert api_cache.catalog_cache is not None
