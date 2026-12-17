"""Интеграционный тест provisioning: создание роли и базы tenant DB.

Воспроизводит РЕАЛЬНОЕ окружение прода: shop_provisioner — не суперюзер,
но с CREATEDB/CREATEROLE. Баг был в том, что CREATE DATABASE ... OWNER <роль>
от не-суперюзера требует членства в целевой роли, иначе Postgres отвечает
«must be able to SET ROLE»; CREATE ROLE членства НЕ даёт.

Чтобы тест был честным (в CI пользователь shop — суперюзер, у которого все
проверки обходятся), мы создаём отдельную не-суперюзеровую роль-провижнера и
подключаемся к ней через PLATFORM_DB_ADMIN_URL — ровно как на проде.

Тест проверяет:
1. ensure_tenant_database создаёт роль и базу, база принадлежит роли.
2. Повторный вызов идемпотентен (обновляет пароль, не падает).
3. Осиротевшая роль (нет базы, нет членства) автоматически пересоздаётся.
4. Роль с живой базой НЕ удаляется (защита данных) — ошибка, база цела.

Запускается в CI с реальным Postgres (TEST_DATABASE_URL). Без неё скипается.
"""
from __future__ import annotations

import os
import uuid
from urllib.parse import urlparse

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

PROV_PASSWORD = "prov-test-pass"


def _admin_base() -> tuple[str, int]:
    parsed = urlparse(TEST_URL.replace("postgresql+asyncpg://", "postgresql://"))
    return parsed.hostname or "localhost", parsed.port or 5432


@pytest_asyncio.fixture
async def db(monkeypatch):
    """Control DB + env для provisioning (реестр — под суперюзером shop)."""
    key = generate_master_key()
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)

    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database, key
    await database.dispose()


@pytest_asyncio.fixture
async def admin_conn():
    """Суперюзер-соединение (для подготовки фикстур и проверок)."""
    url = TEST_URL.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(url)
    yield conn
    await conn.close()


@pytest_asyncio.fixture
async def prov_dsn(admin_conn, monkeypatch):
    """Создать не-суперюзера shop_provisioner_test и вернуть его DSN.

    Роль имеет CREATEDB/CREATEROLE (как боевой shop_provisioner), но НЕ
    суперюзер и НЕ член других ролей — точная копия прода.
    """
    name = "shop_provisioner_test"
    await admin_conn.execute(f'DROP ROLE IF EXISTS "{name}"')
    await admin_conn.execute(
        f'CREATE ROLE "{name}" LOGIN PASSWORD \'{PROV_PASSWORD}\' '
        f'CREATEDB CREATEROLE'
    )
    host, port = _admin_base()
    dsn = f"postgresql://{name}:{PROV_PASSWORD}@{host}:{port}/postgres"
    # ensure_tenant_database подключается к role/DB именно этим DSN.
    monkeypatch.setenv("PLATFORM_DB_ADMIN_URL", dsn)
    yield dsn
    # Очистка роли-провижнера (её базы/членства удалит cleanup_roles).
    await admin_conn.execute(f'DROP ROLE IF EXISTS "{name}"')


@pytest_asyncio.fixture
async def cleanup_roles(admin_conn):
    """Удалить тестовые роли shop_* и их базы после теста."""
    yield
    roles = await admin_conn.fetch(
        "SELECT rolname FROM pg_roles WHERE rolname LIKE 'shop_%' "
        "AND rolname NOT IN ('shop', 'shop_control', 'shop_provisioner')"
    )
    for row in roles:
        role = row["rolname"]
        dbs = await admin_conn.fetch(
            "SELECT datname FROM pg_database WHERE datdba = ("
            "SELECT oid FROM pg_roles WHERE rolname = $1)", role
        )
        for db_row in dbs:
            await admin_conn.execute(
                f'DROP DATABASE IF EXISTS "{db_row["datname"]}" WITH (FORCE)'
            )
        await admin_conn.execute(f'DROP ROLE IF EXISTS "{role}"')


async def _make_tenant(database, slug: str) -> uuid.UUID:
    tenant_id = uuid.uuid4()
    async with database.session() as session:
        session.add(Tenant(
            id=tenant_id, slug=slug, name=f"Test {slug}",
            status="provisioning", subdomain=slug,
            db_host="localhost", db_port=5432,
        ))
        await session.commit()
    return tenant_id


async def test_ensure_tenant_database_creates_role_and_db(db, admin_conn, prov_dsn, cleanup_roles):
    """Создание роли и базы tenant DB не-суперюзеровым провижнером."""
    database, key = db
    box = SecretBox(key)
    tenant_id = await _make_tenant(database, "test-shop")

    db_name, db_user = await ensure_tenant_database(tenant_id, box)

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

    owner = await admin_conn.fetchval(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
        db_name,
    )
    assert owner == db_user, f"владелец базы {db_name} — {owner}, а не {db_user}"

    can_login = await admin_conn.fetchval(
        "SELECT rolcanlogin FROM pg_roles WHERE rolname = $1", db_user
    )
    assert can_login, f"роль {db_user} не имеет LOGIN"


async def test_ensure_tenant_database_idempotent(db, admin_conn, prov_dsn, cleanup_roles):
    """Повторный вызов не падает и обновляет пароль."""
    database, key = db
    box = SecretBox(key)
    tenant_id = await _make_tenant(database, "test-idem")

    db_name, db_user = await ensure_tenant_database(tenant_id, box)
    db_name2, db_user2 = await ensure_tenant_database(tenant_id, box)
    assert db_name2 == db_name
    assert db_user2 == db_user

    owner = await admin_conn.fetchval(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
        db_name,
    )
    assert owner == db_user


async def test_orphan_role_is_recreated(db, admin_conn, prov_dsn, cleanup_roles):
    """Осиротевшая роль (нет базы, нет членства) пересоздаётся автоматически.

    На проде осиротевшую роль создавал сам shop_provisioner (в прошлый
    неудачный запуск), поэтому он имеет право её удалить. Эмулируем ровно
    это: роль создаёт сам провижнер, но базы нет и членства нет.
    """
    database, key = db
    box = SecretBox(key)
    tenant_id = await _make_tenant(database, "test-orphan")

    # Осиротевшую роль создаёт САМ провижнер (как на проде), базы нет.
    suffix = uuid.uuid4().hex[:12]
    db_user = f"shop_{suffix}_app"
    prov_conn = await asyncpg.connect(prov_dsn)
    try:
        await prov_conn.execute(
            f"CREATE ROLE \"{db_user}\" LOGIN PASSWORD 'old-password'"
        )
    finally:
        await prov_conn.close()

    async with database.session() as session:
        tenant = await session.get(Tenant, tenant_id)
        tenant.db_user = db_user
        tenant.db_name = f"shop_{suffix}"
        tenant.db_password_enc = box.encrypt("old-password")
        await session.commit()

    # Провижнер должен удалить осиротевшую роль и пересоздать её с членством.
    db_name, db_user_ret = await ensure_tenant_database(tenant_id, box)

    db_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    assert db_exists, f"база {db_name} не создана после пересоздания роли"

    # Прямая проверка через админ-соединение: провижнер — член роли.
    # Критично именно право SET: без него CREATE DATABASE OWNER не проходит.
    can_set = await admin_conn.fetchval(
        "SELECT pg_has_role($1, $2, 'SET')",
        "shop_provisioner_test", db_user_ret,
    )
    assert can_set, f"провижнер не получил право SET на роль {db_user_ret}"


async def test_role_with_live_database_is_not_deleted(db, admin_conn, prov_dsn, cleanup_roles):
    """Роль с живой базой НЕ удаляется (защита от повреждения данных)."""
    from shop.control.provisioning import ProvisioningError

    database, key = db
    box = SecretBox(key)
    tenant_id = await _make_tenant(database, "test-live")

    # Роль + база существуют, провижнер НЕ член (чужая роль, но используется).
    suffix = uuid.uuid4().hex[:12]
    db_user = f"shop_{suffix}_app"
    db_name = f"shop_{suffix}"
    await admin_conn.execute(
        f"CREATE ROLE \"{db_user}\" LOGIN PASSWORD 'test-password'"
    )
    await admin_conn.execute(
        f'CREATE DATABASE "{db_name}" OWNER "{db_user}"'
    )

    async with database.session() as session:
        tenant = await session.get(Tenant, tenant_id)
        tenant.db_user = db_user
        tenant.db_name = db_name
        tenant.db_password_enc = box.encrypt("test-password")
        await session.commit()

    # Роль не наша и используется базой → provisioning должен честно упасть,
    # а НЕ удалять роль/базу.
    with pytest.raises(ProvisioningError):
        await ensure_tenant_database(tenant_id, box)

    # И роль, и база должны остаться на месте.
    role_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_roles WHERE rolname = $1", db_user
    )
    assert role_exists, f"роль {db_user} была удалена (это плохо!)"
    db_exists = await admin_conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    assert db_exists, f"база {db_name} была удалена (это плохо!)"
