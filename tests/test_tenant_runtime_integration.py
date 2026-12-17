"""Интеграционный тест tenant-runtime на настоящей Postgres (CI).

Проверяем: разрешение магазина по Host и slug, расшифровку токенов/секретов,
feature-флаги и отказ для приостановленного магазина. Tenant DB здесь указывает
на ту же тестовую БД: проверяется контекст и выбор БД, а не физическое
разделение кластеров.
"""
from __future__ import annotations

import os
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from shop.control.crypto import generate_master_key
from shop.control.models import ControlBase
from shop.control.registry import BotSpec, create_tenant
from shop.control.runtime import TenantRuntime
from shop.db.session import Database
from shop.api.dispatcher import Dispatcher
from shop.main import create_app
TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


def _db_params():
    parsed = urlparse(TEST_URL)
    return {
        "db_host": parsed.hostname or "localhost",
        "db_port": parsed.port or 5432,
        "db_name": (parsed.path or "/shop_test").lstrip("/"),
        "db_user": unquote(parsed.username or "shop"),
        "db_password": unquote(parsed.password or "shop"),
    }


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database
    await database.dispose()


def _bot_specs():
    return [
        BotSpec(platform="telegram", token="tg-tenant-token", owner_id="42",
                webhook_secret="tg-tenant-secret"),
        BotSpec(platform="max", token="max-tenant-token", owner_id="7",
                webhook_secret="max-tenant-secret"),
    ]


async def test_runtime_resolves_host_and_slug(db, monkeypatch):
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    async with db.session() as session:
        await create_tenant(
            session,
            slug="linda",
            name="Linda",
            bots=_bot_specs(),
            features={"agent_api": True},
            status="active",
            master_key=key,
            **_db_params(),
        )

    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(
        legacy,
        legacy_slug="shop",
        control_db=control,
        master_key=key,
    )
    try:
        ctx = await runtime.resolve_host("Linda.AikeyBot.ru:443")
        assert ctx is not None
        assert ctx.slug == "linda"
        assert ctx.primary_host == "linda.aikeybot.ru"
        assert ctx.telegram_token == "tg-tenant-token"
        assert ctx.max_token == "max-tenant-token"
        assert ctx.telegram_owner_id == "42"
        assert ctx.max_owner_id == "7"
        assert ctx.webhook_secrets["telegram"] == "tg-tenant-secret"
        assert ctx.webhook_secrets["max"] == "max-tenant-secret"
        assert ctx.features["agent_api"] is True

        by_slug = await runtime.resolve_slug("linda")
        assert by_slug is not None and by_slug.slug == "linda"
        assert await runtime.resolve_host("nobody.aikeybot.ru") is None
    finally:
        await runtime.close()
        await legacy.dispose()


async def test_runtime_rejects_suspended_tenant(db, monkeypatch):
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    async with db.session() as session:
        await create_tenant(
            session,
            slug="sleepy",
            name="Sleepy",
            bots=_bot_specs(),
            status="suspended",
            master_key=key,
            **_db_params(),
        )
    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(
        legacy, legacy_slug="shop", control_db=control, master_key=key
    )
    try:
        assert await runtime.resolve_host("sleepy.aikeybot.ru") is None
    finally:
        await runtime.close()
        await legacy.dispose()


async def test_runtime_resolves_provisioning_tenant_for_healthcheck(db, monkeypatch):
    """Магазин в статусе provisioning резолвится — для health-check активации.

    Regression: новый магазин не мог пройти собственный health-check
    (/app/ с его Host), потому что рантайм резолвил только active, а
    активация ставит status=active уже ПОСЛЕ проверки — замкнутый круг.
    """
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    async with db.session() as session:
        await create_tenant(
            session,
            slug="freshshop",
            name="Fresh Shop",
            bots=_bot_specs(),
            status="provisioning",
            master_key=key,
            **_db_params(),
        )
    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(
        legacy, legacy_slug="shop", control_db=control, master_key=key
    )
    try:
        ctx = await runtime.resolve_host("freshshop.aikeybot.ru")
        assert ctx is not None, "provisioning-магазин должен резолвиться для health-check"
        assert ctx.slug == "freshshop"
        assert ctx.primary_host == "freshshop.aikeybot.ru"
        # suspended по-прежнему не резолвится (защита от отключённых магазинов).
        assert await runtime.resolve_host("sleepy.aikeybot.ru") is None
    finally:
        await runtime.close()
        await legacy.dispose()


async def test_app_tenant_middleware_serves_known_host_and_404_unknown(db, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from shop import config

    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    async with db.session() as session:
        await create_tenant(
            session,
            slug="linda",
            name="Linda",
            bots=_bot_specs(),
            status="active",
            master_key=key,
            **_db_params(),
        )
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    monkeypatch.setattr(config, "MULTITENANT_RUNTIME_ENABLED", True)

    legacy = Database(TEST_URL)
    app = create_app(dispatcher=Dispatcher(), database=legacy)
    async with TestClient(TestServer(app)) as client:
        r = await client.get("/app/", headers={"Host": "linda.aikeybot.ru"})
        assert r.status == 200
        r = await client.get("/app/", headers={"Host": "unknown.aikeybot.ru"})
        assert r.status == 404
        r = await client.get("/", headers={"Host": "127.0.0.1:8080"})
        assert r.status == 200
