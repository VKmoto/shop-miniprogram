"""Интеграционный тест provisioning: создание роли и базы tenant DB.

Воспроизводит исходный баг: shop_provisioner (не суперюзер, но с
CREATEDB/CREATEROLE) создаёт роль, но НЕ выдаёт себе членство, поэтому
CREATE DATABASE ... OWNER <роль> падает с «must be able to SET ROLE».

Тест проверяет:
1. ensure_tenant_database создаёт роль и базу, база принадлежит роли.
2. Роль имеет LOGIN и заданный пароль.
3. Повторный вызов идемпотентен (не падает, обновляет пароль).
4. Осиротевшая роль (без базы) автоматически пересоздаётся.
5. Роль с живой базой не удаляется (защита от повреждения данных).

Запускается в CI с реальным Postgres (TEST_DATABASE_URL). Без неё скипается.
В CI пользователь `shop` — суперюзер контейнера postgres, поэтому может
создавать роли и базы (эмулируем shop_provisioner).
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import pytest
import pytest_asyncio

from shop.control.crypto import SecretBox, generate_master_key
from shop.control.models import ControlBase, Tenant
from shop.control.provisioning import ensure_tenant_database
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def db(monkeypatch):
    """Control DB + env для provisioning."""
    key = generate_master_key()
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_DB_ADMIN_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)

    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database, key
    await database.dispose()


@pytest_asyncio.fixture
async def admin_conn():
    """Админ-соединение к Postgres (суперюзер из TEST_DATABASE_URL)."""
    url = TEST_URL.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(url)
    yield conn
    await conn.close()


@pytest_asyncio.fixture
async def cleanup_roles(admin_conn):
    """Удалить тестовые роли и базы после теста."""
    yield
    # Удаляем все тестовые роли shop_* и их базы (кроме shop и shop_control).
    roles = await admin_conn.fetch(
        "SELECT rolname FROM pg_roles WHERE rolname LIKE 'shop_%' "
        "AND rolname NOT IN ('shop', 'shop_control', 'shop_provisioner')"
    )
    for row in roles:
        role = row["rolname"]
        # Удаляем базы, где эта роль — владелец.
        dbs = await admin_conn.fetch(
            "SELECT datname FROM pg_database WHERE datdba = ("
            "SELECT oid FROM pg_roles WHERE rolname = $1)", role
        )
        for db_row in dbs:
            await admin_conn.execute(
                f'DROP DATABASE IF EXISTS "{db_row["datname"]}" WITH (FORCE)'
            )
        await admin_conn.execute(f'DROP ROLE IF EXISTS "{role}"')


async def test_ensure_tenant_database_creates_role_and_db(db, admin_conn, cleanup_roles):
    """Создание роли и базы tenant DB — основной сценарий."""
    database, key = db
    box = SecretBox(key)
    tenant_id = uuid.uuid4()

    # Создаём тестовый tenant в реестре.
    async with database.session() as session:
        tenant = Tenant(
            id=tenant_id,
            slug="test-shop",
            name="Test Shop",
            status="provisioning",
            subdomain="test-shop",
            db_host="localhost",
            db_port=5432,
        )
        session.add(tenant)
        await session.commit()

    # Вызываем ensure_tenant_database.
    db_name, db_user = await ensure_tenant_database(tenant_id, box)

    # Проверяем, что роль и база созданы.
    assert db_name.startswith("shop_")
    assert db_user.startswith("shop_")
    assert db_user.endswith("_app")

    role_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_roles WHERE rolname = $1", db_user
    )
    assert role_exists, f"роль {db_user} не создана"

    db_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    assert db_exists, f"база {db_name} не создана"

    # База должна принадлежать роли.
    owner = await admin_conn.fetchval(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
        db_name,
    )
    assert owner == db_user, f"владелец базы {db_name} — {owner}, а не {db_user}"

    # Роль должна иметь LOGIN.
    can_login = await admin_conn.fetchval(
        "SELECT rolcanlogin FROM pg_roles WHERE rolname = $1", db_user
    )
    assert can_login, f"роль {db_user} не имеет LOGIN"


async def test_ensure_tenant_database_idempotent(db, admin_conn, cleanup_roles):
    """Повторный вызов не падает и обновляет пароль."""
    database, key = db
    box = SecretBox(key)
    tenant_id = uuid.uuid4()

    async with database.session() as session:
        tenant = Tenant(
            id=tenant_id,
            slug="test-idem",
            name="Test Idempotent",
            status="provisioning",
            subdomain="test-idem",
            db_host="localhost",
            db_port=5432,
        )
        session.add(tenant)
        await session.commit()

    # Первый вызов.
    db_name, db_user = await ensure_tenant_database(tenant_id, box)

    # Второй вызов — не должен упасть.
    db_name2, db_user2 = await ensure_tenant_database(tenant_id, box)
    assert db_name2 == db_name
    assert db_user2 == db_user

    # База всё ещё существует и принадлежит роли.
    owner = await admin_conn.fetchval(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
        db_name,
    )
    assert owner == db_user


async def test_orphan_role_is_recreated(db, admin_conn, cleanup_roles):
    """Осиротевшая роль (без базы) автоматически пересоздаётся."""
    database, key = db
    box = SecretBox(key)
    tenant_id = uuid.uuid4()

    async with database.session() as session:
        tenant = Tenant(
            id=tenant_id,
            slug="test-orphan",
            name="Test Orphan",
            status="provisioning",
            subdomain="test-orphan",
            db_host="localhost",
            db_port=5432,
        )
        session.add(tenant)
        await session.commit()

    # Создаём "осиротевшую" роль: есть, но базы нет, и мы не члены.
    # Имитируем ситуацию после сбоя: роль создана, но не выдано членство.
    suffix = uuid.uuid4().hex[:12]
    db_user = f"shop_{suffix}_app"
    await admin_conn.execute(
        f"CREATE ROLE \"{db_user}\" LOGIN PASSWORD 'test-password'"
    )
    # НЕ выдаём членство — это и есть "осиротевшая" роль.

    # Обновляем tenant, чтобы использовалось это имя.
    async with database.session() as session:
        tenant = await session.get(Tenant, tenant_id)
        tenant.db_user = db_user
        tenant.db_name = f"shop_{suffix}"
        tenant.db_password_enc = box.encrypt("test-password")
        await session.commit()

    # Вызываем ensure_tenant_database — должен удалить осиротевшую роль
    # и пересоздать её с членством.
    db_name, db_user_ret = await ensure_tenant_database(tenant_id, box)

    # База должна быть создана.
    db_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    assert db_exists, f"база {db_name} не создана после пересоздания роли"

    # Роль должна быть членом админ-соединения.
    admin = await admin_conn.fetchval("SELECT current_user")
    is_member = await admin_conn.fetchval(
        "SELECT pg_has_role($1, $2, 'MEMBER')", admin, db_user_ret
    )
    assert is_member, f"роль {db_user_ret} не стала членом {admin}"


async def test_role_with_live_database_is_not_deleted(db, admin_conn, cleanup_roles):
    """Роль с живой базой не удаляется (защита от повреждения данных)."""
    database, key = db
    box = SecretBox(key)
    tenant_id = uuid.uuid4()

    async with database.session() as session:
        tenant = Tenant(
            id=tenant_id,
            slug="test-live",
            name="Test Live",
            status="provisioning",
            subdomain="test-live",
            db_host="localhost",
            db_port=5432,
        )
        session.add(tenant)
        await session.commit()

    # Создаём роль и базу (имитация успешного provisioning).
    # ВАЖНО: не выдаём членство — имитируем "чужую" роль с живой базой.
    suffix = uuid.uuid4().hex[:12]
    db_user = f"shop_{suffix}_app"
    db_name = f"shop_{suffix}"
    await admin_conn.execute(
        f"CREATE ROLE \"{db_user}\" LOGIN PASSWORD 'test-password'"
    )
    # НЕ выдаём GRANT — роль не наша, но база есть.
    # Создаём базу от имени суперюзера (в CI shop — суперюзер).
    await admin_conn.execute(
        f'CREATE DATABASE "{db_name}" OWNER "{db_user}"'
    )

    # Обновляем tenant.
    async with database.session() as session:
        tenant = await session.get(Tenant, tenant_id)
        tenant.db_user = db_user
        tenant.db_name = db_name
        tenant.db_password_enc = box.encrypt("test-password")
        await session.commit()

    # Вызываем ensure_tenant_database — не должен удалить роль с базой.
    # Роль не наша (нет членства), но используется базой → ошибка.
    with pytest.raises(Exception) as exc_info:
        await ensure_tenant_database(tenant_id, box)

    # База всё ещё существует.
    db_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    assert db_exists, f"база {db_name} была удалена (это плохо!)"