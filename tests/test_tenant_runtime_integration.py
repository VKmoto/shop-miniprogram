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
