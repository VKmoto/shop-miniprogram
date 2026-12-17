"""Этап 8: восстановление/экспорт/удаление магазина (CLI + host-agent).

CLI-команды export-tenant/restore-tenant/delete-tenant работают через
host-agent (узелкий API Nginx/certbot/бэкапов на VPS). В тесте host-agent
подменяется заглушкой: проверяем логику CLI (выбор последнего успешного
бэкапа, --confirm, защита shop, статусы после удаления), а не сам host-agent.
"""
from __future__ import annotations

import os
import uuid
from argparse import Namespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from shop.control import cli
from shop.control.crypto import generate_master_key  # noqa: F401 — используется в fixture
from shop.control.models import AuditLog, BackupRun, ControlBase, Tenant, TenantBot
from shop.control.registry import BotSpec, create_tenant, get_tenant_by_slug
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


def _db_params():
    from urllib.parse import unquote, urlparse

    parsed = urlparse(TEST_URL)
    return {
        "db_host": parsed.hostname or "localhost",
        "db_port": parsed.port or 5432,
        "db_name": "shop_test",
        "db_user": unquote(parsed.username or "shop"),
        "db_password": unquote(parsed.password or "shop"),
    }


@pytest_asyncio.fixture
async def control_db(monkeypatch):
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    key = generate_master_key()
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    database.key = key
    yield database
    await database.dispose()


async def _make_tenant(control_db, slug: str, key: str) -> Tenant:
    specs = [BotSpec(platform="telegram", token="123456:TEST", owner_id="42")]
    async with control_db.session() as session:
        return await create_tenant(
            session, slug=slug, name=slug.title(), bots=specs, status="active",
            master_key=key, **_db_params(),
        )


async def _add_backup(control_db, tenant_id: uuid.UUID, path: str, status: str = "success"):
    async with control_db.session() as session:
        run = BackupRun(
            tenant_id=tenant_id, scope="tenant", database_name="shop_x",
            status=status, path=path, size_bytes=100,
        )
        session.add(run)
        await session.flush()
        return run.id


# ------------------------------------------------------------------ export
async def test_export_tenant_downloads_last_success_backup(control_db, monkeypatch, tmp_path):
    tenant = await _make_tenant(control_db, "linda", control_db.key)
    await _add_backup(control_db, tenant.id, "/backups/shop/linda/old.sql", status="failed")
    await _add_backup(control_db, tenant.id, "/backups/shop/linda/new.sql")

    captured: dict = {}

    async def fake_download(name: str, output) -> int:
        captured["name"] = name
        captured["output"] = str(output)
        return 123

    monkeypatch.setattr("shop.control.host_agent.host_agent_download_backup", fake_download)
    args = Namespace(slug="linda", output=str(tmp_path / "out.sql"))
    code = await cli._export_tenant(args)
    assert code == 0
    assert captured["name"] == "new.sql"
    assert captured["output"].endswith("out.sql")

    async with control_db.session() as session:
        audit = await session.scalar(
            select(AuditLog).where(AuditLog.action == "tenant.export")
        )
    assert audit is not None and audit.target == "linda"


async def test_export_tenant_without_backup_returns_1(control_db, monkeypatch):
    await _make_tenant(control_db, "empty", control_db.key)
    args = Namespace(slug="empty", output="")
    code = await cli._export_tenant(args)
    assert code == 1


# ----------------------------------------------------------------- restore
async def test_restore_tenant_calls_host_agent_with_last_backup(control_db, monkeypatch):
    tenant = await _make_tenant(control_db, "linda", control_db.key)
    await _add_backup(control_db, tenant.id, "/backups/shop/linda/first.sql")
    await _add_backup(control_db, tenant.id, "/backups/shop/linda/second.sql")

    captured: dict = {}

    async def fake_post(path: str, payload: dict, *, timeout: float = 300.0) -> dict:
        captured["path"] = path
        captured["payload"] = payload
        return {"ok": True, "safety_backup": "safety.sql"}

    monkeypatch.setattr("shop.control.host_agent.host_agent_post", fake_post)
    args = Namespace(slug="linda", backup_name="", confirm="linda")
    code = await cli._restore_tenant(args)
    assert code == 0
    assert captured["path"] == "/restore-backup"
    assert captured["payload"]["name"] == "second.sql"
    assert captured["payload"]["database"] == "shop_test"
    assert captured["payload"]["confirm"] == "shop_test"

    async with control_db.session() as session:
        audit = await session.scalar(
            select(AuditLog).where(AuditLog.action == "tenant.restore")
        )
    assert audit is not None


async def test_restore_tenant_requires_confirm(control_db):
    await _make_tenant(control_db, "linda", control_db.key)
    args = Namespace(slug="linda", backup_name="", confirm="WRONG")
    code = await cli._restore_tenant(args)
    assert code == 2


async def test_restore_tenant_unknown_slug_returns_1(control_db):
    args = Namespace(slug="ghost", backup_name="", confirm="ghost")
    code = await cli._restore_tenant(args)
    assert code == 1


# ------------------------------------------------------------------ delete
async def test_delete_tenant_protects_shop(control_db):
    args = Namespace(slug="shop", confirm="shop")
    code = await cli._delete_tenant(args)
    assert code == 2


async def test_delete_tenant_requires_confirm(control_db):
    await _make_tenant(control_db, "linda", control_db.key)
    args = Namespace(slug="linda", confirm="nope")
    code = await cli._delete_tenant(args)
    assert code == 2


async def test_delete_tenant_marks_deleted_and_calls_host_agent(control_db, monkeypatch):
    tenant = await _make_tenant(control_db, "linda", control_db.key)

    captured: dict = {}

    async def fake_post(path: str, payload: dict, *, timeout: float = 300.0) -> dict:
        captured["path"] = path
        captured["payload"] = payload
        return {"ok": True, "final_backup": "final.sql"}

    monkeypatch.setattr("shop.control.host_agent.host_agent_post", fake_post)
    # delete_webhook адаптеров — тоже заглушка (сети нет)
    import shop.messengers.telegram as tg_mod

    class FakeTelegramAdapter:
        def __init__(self, token: str) -> None:
            self.token = token

        async def delete_webhook(self):
            return True

        async def close(self):
            return None

    monkeypatch.setattr(tg_mod, "TelegramAdapter", FakeTelegramAdapter)

    args = Namespace(slug="linda", confirm="linda")
    code = await cli._delete_tenant(args)
    assert code == 0
    assert captured["path"] == "/delete-tenant"
    assert captured["payload"]["database"] == "shop_test"
    assert captured["payload"]["hostname"] == "linda.aikeybot.ru"

    async with control_db.session() as session:
        tenant = await get_tenant_by_slug(session, "linda")
        assert tenant is not None
        assert tenant.status == "deleted"
        bots = (await session.scalars(
            select(TenantBot).where(TenantBot.tenant_id == tenant.id)
        )).all()
        assert all(b.webhook_status == "deleted" for b in bots)
        audit = await session.scalar(
            select(AuditLog).where(AuditLog.action == "tenant.delete")
        )
    assert audit is not None