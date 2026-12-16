"""Интеграционные тесты реестра на настоящей Postgres (CI: TEST_DATABASE_URL).

Проверяем главное для управляющего контура: запись магазина, шифрование
секретов, поиск по slug/Host и уникальность. Без TEST_DATABASE_URL модуль
скипается — как остальные интеграционные тесты.
"""
from __future__ import annotations

import os

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError

from shop.control.crypto import SecretBox, generate_master_key
from shop.control.models import ControlBase, Plan, Tenant, TenantBot
from shop.control.registry import (
    BotSpec,
    create_plan,
    create_tenant,
    get_tenant_bots,
    get_tenant_by_host,
    get_tenant_by_slug,
    list_tenants,
    tenant_host,
    validate_slug,
)
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database
    await database.dispose()


def test_validate_slug_rules():
    assert validate_slug("linda") == "linda"
    assert validate_slug(" Linda-2 ") == "linda-2"
    for bad in ("", "admin", "hooks", "a.b", "a_b", "-bad", "bad-"):
        with pytest.raises(ValueError):
            validate_slug(bad)


def test_tenant_host_default_domain():
    assert tenant_host("linda", "Example.test") == "linda.example.test"


async def test_create_tenant_encrypts_and_resolves(db):
    key = generate_master_key()
    async with db.session() as session:
        plan = await create_plan(
            session, code="start", name="Старт", features={"agent_api": False}
        )
        tenant = await create_tenant(
            session,
            slug="linda",
            name="Linda Shop",
            plan_id=plan.id,
            bots=[
                BotSpec(
                    platform="telegram",
                    token="tg-secret-token",
                    owner_id="42",
                    webhook_secret="tg-webhook-secret",
                ),
                BotSpec(
                    platform="max",
                    token="max-secret-token",
                    owner_id="7",
                    webhook_secret="max-webhook-secret",
                ),
            ],
            db_host="postgres",
            db_port=5432,
            db_name="shop_linda",
            db_user="shop_linda",
            db_password="tenant-db-password",
            master_key=key,
        )
        tenant_id = tenant.id
        host = tenant_host("linda")
        assert tenant.status == "provisioning"
        assert tenant.plan_id == plan.id

    box = SecretBox(key)
    async with db.session() as session:
        by_slug = await get_tenant_by_slug(session, "linda")
        by_host = await get_tenant_by_host(session, host)
        assert by_slug is not None and by_host is not None
        assert by_slug.id == tenant_id and by_host.id == tenant_id
        assert by_slug.db_password_enc != "tenant-db-password"
        assert box.decrypt(by_slug.db_password_enc) == "tenant-db-password"
        bots = await get_tenant_bots(session, tenant_id)
        assert {b.platform for b in bots} == {"telegram", "max"}
        tg = next(b for b in bots if b.platform == "telegram")
        assert tg.token_enc != "tg-secret-token"
        assert box.decrypt(tg.token_enc) == "tg-secret-token"
        assert box.decrypt(tg.webhook_secret_enc) == "tg-webhook-secret"
        assert tg.owner_id == "42"
        assert tg.enabled is True
        assert [t.slug for t in await list_tenants(session)] == ["linda"]

    # пароль и токены не должны лежать открытым текстом
    async with db.session() as session:
        result = await session.execute(
            Tenant.__table__.select().where(Tenant.slug == "linda")
        )
        row = result.mappings().first()
        assert row is not None
        assert "tenant-db-password" not in str(dict(row))
        bot = await session.get(TenantBot, tg.id)
        assert "tg-secret-token" not in str(bot.token_enc)


async def test_duplicate_slug_is_rejected(db):
    key = generate_master_key()
    kwargs = dict(
        name="Shop",
        bots=[BotSpec(platform="telegram", token="token-1", owner_id="1")],
        master_key=key,
    )
    async with db.session() as session:
        await create_tenant(session, slug="linda", **kwargs)
    with pytest.raises(IntegrityError):
        async with db.session() as session:
            await create_tenant(session, slug="linda", **kwargs)


async def test_create_tenant_rejects_duplicate_platform(db):
    key = generate_master_key()
    with pytest.raises(ValueError):
        async with db.session() as session:
            await create_tenant(
                session,
                slug="linda",
                name="Shop",
                bots=[
                    BotSpec(platform="telegram", token="a"),
                    BotSpec(platform="telegram", token="b"),
                ],
                master_key=key,
            )
