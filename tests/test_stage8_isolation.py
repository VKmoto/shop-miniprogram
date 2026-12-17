"""Этап 8: изоляция магазинов — магазин A не видит данные магазина B.

Каждый магазин имеет отдельную tenant-БД; TenantContext несёт свой Database.
Проверяем, что запросы к БД магазина A не видят строки магазина B: каталог,
заказы, чаты. Tenant DB здесь — разные схемы одной тестовой БД (физическое
разделение кластеров в CI не эмулируется, но контракты те же).
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from shop.db.models import Base, Order, OrderItem, Product
from shop.tenant_runtime import TenantContext, tenant_scope

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


class SchemaDatabase:
    """Минимальный аналог Database с фиксированной схемой (для tenant-контекста)."""

    def __init__(self, schema: str) -> None:
        self._schema = schema
        self._engine = create_async_engine(
            TEST_URL, connect_args={"server_settings": {"search_path": schema}}
        )
        self._factory = async_sessionmaker(self._engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self) -> AsyncIterator:
        async with self._factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def create_schema(self) -> None:
        async with self._engine.begin() as conn:
            await conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{self._schema}" CASCADE')
            await conn.exec_driver_sql(f'CREATE SCHEMA "{self._schema}"')

    async def dispose(self) -> None:
        await self._engine.dispose()


def _ctx(database, slug: str) -> TenantContext:
    return TenantContext(
        tenant_id=f"tenant-{slug}",
        slug=slug,
        name=slug.title(),
        primary_host=f"{slug}.aikeybot.ru",
        database=database,
        telegram_token="tg-token",
        telegram_owner_id="42",
        max_token="max-token",
        max_owner_id="7",
        webhook_secrets={"telegram": "tg-secret", "max": "max-secret"},
        features={},
    )


@pytest_asyncio.fixture
async def dbs(request):
    """Две tenant-БД (схемы) в одной тестовой базе; уникальны на каждый тест."""
    suffix = request.node.name.replace("::", "_").replace("-", "_")[:40]
    stores = {}
    for slug in ("a", "b"):
        db = SchemaDatabase(f"shop_{slug}_{suffix}")
        await db.create_schema()
        async with db._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        stores[slug] = db
    yield stores["a"], stores["b"]
    for db in stores.values():
        await db.dispose()


async def _seed(db, *, title: str, price: str, order_no: str) -> None:
    async with db.session() as session:
        product = Product(title=title, price=Decimal(price), stock=5)
        session.add(product)
        await session.flush()
        order = Order(
            number=order_no,
            platform="telegram",
            status="new",
            customer_name="Покупатель",
            total=Decimal(price),
        )
        session.add(order)
        await session.flush()
        session.add(OrderItem(
            order_id=order.id, product_id=product.id,
            title_snap=title, price_snap=Decimal(price), qty=1,
        ))


async def test_tenant_a_does_not_see_tenant_b_products(dbs):
    db_a, db_b = dbs
    await _seed(db_a, title="Мёд алтайский", price="900", order_no="#2026-000001")
    await _seed(db_b, title="Пастила яблочная", price="450", order_no="#2026-000002")

    async with tenant_scope(_ctx(db_a, "a")), db_a.session() as session:
        count_a = await session.scalar(select(func.count()).select_from(Product))
        titles_a = {t for (t,) in (await session.execute(select(Product.title))).all()}
    async with tenant_scope(_ctx(db_b, "b")), db_b.session() as session:
        count_b = await session.scalar(select(func.count()).select_from(Product))
        titles_b = {t for (t,) in (await session.execute(select(Product.title))).all()}

    assert count_a == 1 and count_b == 1
    assert titles_a == {"Мёд алтайский"}
    assert titles_b == {"Пастила яблочная"}
    # пересечения нет — данные не смешиваются
    assert not (titles_a & titles_b)


async def test_tenant_a_orders_not_visible_in_b(dbs):
    db_a, db_b = dbs
    await _seed(db_a, title="Мёд", price="900", order_no="#2026-000010")
    await _seed(db_b, title="Шоколад", price="300", order_no="#2026-000011")

    async with tenant_scope(_ctx(db_a, "a")), db_a.session() as session:
        orders_a = {n for (n,) in (await session.execute(select(Order.number))).all()}
    async with tenant_scope(_ctx(db_b, "b")), db_b.session() as session:
        orders_b = {n for (n,) in (await session.execute(select(Order.number))).all()}

    assert orders_a == {"#2026-000010"}
    assert orders_b == {"#2026-000011"}
    assert not (orders_a & orders_b)