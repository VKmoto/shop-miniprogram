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
