"""Интеграционный тест панели хостера на настоящей Postgres (CI)."""
from __future__ import annotations

import os
import re

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select

from shop.api.dispatcher import Dispatcher
from shop.control.auth import generate_totp_secret, hash_password, totp_code
from shop.control.crypto import SecretBox, generate_master_key
from shop.control.models import AdminUser, ControlBase, ProvisioningJob, Tenant
from shop.db.session import Database
from shop.main import create_app

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def control_db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database
    await database.dispose()


async def test_panel_login_and_create_tenant(control_db, monkeypatch):
    key = generate_master_key()
    secret = generate_totp_secret()
    password = "admin-password-1"
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    monkeypatch.setenv("PLATFORM_ADMIN_HOST", "admin.aikeybot.ru")
    monkeypatch.setenv("PLATFORM_HOOKS_HOST", "hooks.aikeybot.ru")
    monkeypatch.setenv("MULTITENANT_RUNTIME_ENABLED", "false")

    async with control_db.session() as session:
        session.add(AdminUser(
            login="admin",
            password_hash=hash_password(password),
            totp_secret_enc=SecretBox(key).encrypt(secret),
            is_active=True,
        ))

    app = create_app(dispatcher=Dispatcher(), database=Database(TEST_URL))
    async with TestClient(TestServer(app)) as client:
        r = await client.get("/admin/", headers={"Host": "admin.aikeybot.ru"}, allow_redirects=False)
        assert r.status == 302
        assert r.headers["Location"].endswith("/admin/login")

        r = await client.post(
            "/admin/login",
            data={"login": "admin", "password": password, "code": totp_code(secret)},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302, await r.text()
        assert r.headers["Location"].endswith("/admin/")

        r = await client.get("/admin/", headers={"Host": "admin.aikeybot.ru"})
        assert r.status == 200
        html = await r.text()
        assert "Магазины" in html
        match = re.search(r'name="csrf" value="([^"]+)"', html)
        assert match is not None
        csrf = match.group(1)

        r = await client.post(
            "/admin/tenants",
            data={
                "csrf": csrf,
                "slug": "linda",
                "name": "Linda Shop",
                "telegram_token": "123456:TEST-token",
                "telegram_owner_id": "42",
                "agent_api": "1",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302, await r.text()
        assert "notice=" in r.headers["Location"]

    async with control_db.session() as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
        assert tenant is not None
        assert tenant.status == "provisioning"
        assert tenant.features.get("agent_api") is True
        job = await session.scalar(
            select(ProvisioningJob).where(ProvisioningJob.tenant_id == tenant.id)
        )
        assert job is not None
        assert job.status == "pending"
        assert job.kind == "create_tenant"


async def _admin_session(control_db, key: str, password: str = "admin-password-1"):
    """Создать администратора и вернуть TOTP-секрет."""
    from shop.control.auth import generate_totp_secret, hash_password
    from shop.control.crypto import SecretBox
    from shop.control.models import AdminUser

    secret = generate_totp_secret()
    async with control_db.session() as session:
        session.add(AdminUser(
            login="admin",
            password_hash=hash_password(password),
            totp_secret_enc=SecretBox(key).encrypt(secret),
            is_active=True,
        ))
    return secret


async def test_panel_suspend_resume_retry(control_db, monkeypatch):
    from shop.control.auth import totp_code
    from shop.control.crypto import generate_master_key
    from shop.control.models import AuditLog, ProvisioningJob, Tenant

    key = generate_master_key()
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    monkeypatch.setenv("PLATFORM_ADMIN_HOST", "admin.aikeybot.ru")
    monkeypatch.setenv("PLATFORM_HOOKS_HOST", "hooks.aikeybot.ru")
    monkeypatch.setenv("MULTITENANT_RUNTIME_ENABLED", "false")

    secret = await _admin_session(control_db, key)
    app = create_app(dispatcher=Dispatcher(), database=Database(TEST_URL))
    async with TestClient(TestServer(app)) as client:
        # логин
        r = await client.post(
            "/admin/login",
            data={"login": "admin", "password": "admin-password-1", "code": totp_code(secret)},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302
        r = await client.get("/admin/", headers={"Host": "admin.aikeybot.ru"})
        html = await r.text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)

        # создаём магазин
        r = await client.post(
            "/admin/tenants",
            data={
                "csrf": csrf,
                "slug": "linda",
                "name": "Linda Shop",
                "telegram_token": "123456:TEST-token",
                "telegram_owner_id": "42",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302

        # приостановка
        r = await client.post(
            "/admin/tenants/linda/action",
            data={"csrf": csrf, "action": "suspend"},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302
        async with control_db.session() as session:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
            assert tenant.status == "suspended"
            assert tenant.suspended_at is not None

        # возобновление
        r = await client.post(
            "/admin/tenants/linda/action",
            data={"csrf": csrf, "action": "resume"},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302
        async with control_db.session() as session:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
            assert tenant.status == "active"
            assert tenant.suspended_at is None

        # повтор provisioning
        r = await client.post(
            "/admin/tenants/linda/action",
            data={"csrf": csrf, "action": "retry"},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302
        async with control_db.session() as session:
            job = await session.scalar(
                select(ProvisioningJob)
                .where(ProvisioningJob.tenant_id == tenant.id)
                .order_by(ProvisioningJob.id.desc())
            )
            assert job.status == "pending"

        # аудит записан
        async with control_db.session() as session:
            actions = {a.action for a in (await session.scalars(select(AuditLog))).all()}
        assert "tenant.suspend" in actions
        assert "tenant.resume" in actions
        assert "tenant.retry" in actions


async def test_panel_bots_add_update_delete(control_db, monkeypatch):
    """Добавление/изменение/удаление бота магазина через панель."""
    from shop.control.auth import totp_code
    from shop.control.crypto import generate_master_key
    from shop.control.models import AuditLog, Tenant, TenantBot

    key = generate_master_key()
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    monkeypatch.setenv("PLATFORM_ADMIN_HOST", "admin.aikeybot.ru")
    monkeypatch.setenv("PLATFORM_HOOKS_HOST", "hooks.aikeybot.ru")
    monkeypatch.setenv("MULTITENANT_RUNTIME_ENABLED", "false")

    # Сеть не дёргаем: адаптеры мессенджеров мокаются.
    class FakeAdapter:
        def __init__(self, *args, **kwargs):
            self.registered = []

        async def register_webhook(self, url, secret):
            self.registered.append((url, secret))
            return True

        async def delete_webhook(self):
            return True

        async def close(self):
            return None

    monkeypatch.setattr("shop.messengers.telegram.TelegramAdapter", FakeAdapter)
    monkeypatch.setattr("shop.messengers.max.MaxAdapter", FakeAdapter)

    secret = await _admin_session(control_db, key)
    app = create_app(dispatcher=Dispatcher(), database=Database(TEST_URL))
    async with TestClient(TestServer(app)) as client:
        r = await client.post(
            "/admin/login",
            data={"login": "admin", "password": "admin-password-1", "code": totp_code(secret)},
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302
        r = await client.get("/admin/", headers={"Host": "admin.aikeybot.ru"})
        html = await r.text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)

        # создаём магазин с telegram-ботом
        r = await client.post(
            "/admin/tenants",
            data={
                "csrf": csrf,
                "slug": "linda",
                "name": "Linda Shop",
 "telegram_token": "123456:TEST-token",
                "telegram_owner_id": "42",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302

        # добавляем MAX-бота
        r = await client.post(
            "/admin/tenants/linda/bots",
            data={
                "csrf": csrf,
                "action": "add",
                "platform": "max",
                "token": "max-test-token",
                "owner_id": "777",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302, await r.text()
        assert "notice=" in r.headers["Location"]

        async with control_db.session() as session:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
            bots = (await session.scalars(
                select(TenantBot).where(TenantBot.tenant_id == tenant.id)
            )).all()
            platforms = {b.platform for b in bots}
            assert platforms == {"telegram", "max"}
            max_bot = next(b for b in bots if b.platform == "max")
            assert max_bot.owner_id == "777"
            assert max_bot.enabled is True
            assert max_bot.webhook_status == "registered"

        # меняем owner_id и токен telegram-бота
        r = await client.post(
            "/admin/tenants/linda/bots",
            data={
                "csrf": csrf,
                "action": "update",
                "platform": "telegram",
                "token": "123456:NEW-token",
                "owner_id": "999",
                "enabled": "on",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302, await r.text()

        async with control_db.session() as session:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
            tg_bot = await session.scalar(
                select(TenantBot).where(
                    TenantBot.tenant_id == tenant.id, TenantBot.platform == "telegram"
                )
            )
            assert tg_bot.owner_id == "999"
            from shop.control.crypto import SecretBox

            box = SecretBox(key)
            assert box.decrypt(tg_bot.token_enc) == "123456:NEW-token"

        # удаляем MAX-бота
        r = await client.post(
            "/admin/tenants/linda/bots",
            data={
                "csrf": csrf,
                "action": "delete",
                "platform": "max",
            },
            headers={"Host": "admin.aikeybot.ru"},
            allow_redirects=False,
        )
        assert r.status == 302, await r.text()

        async with control_db.session() as session:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == "linda"))
            bots = (await session.scalars(
                select(TenantBot).where(TenantBot.tenant_id == tenant.id)
            )).all()
            assert {b.platform for b in bots} == {"telegram"}

        # аудит записан
        async with control_db.session() as session:
            actions = {a.action for a in (await session.scalars(select(AuditLog))).all()}
        assert "tenant.bots.add" in actions
        assert "tenant.bots.update" in actions
        assert "tenant.bots.delete" in actions
