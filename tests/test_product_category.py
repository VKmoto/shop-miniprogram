"""Фоновое присвоение раздела товарам, созданным до обязательности раздела."""
from __future__ import annotations

import os
from decimal import Decimal

import pytest
import pytest_asyncio

from shop.db import catalog_repo
from shop.db.models import Base, Category, Product
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


async def test_assigns_first_category_to_products_without_one(db):
    async with db.session() as session:
        first = Category(name="Первый")
        second = Category(name="Второй")
        session.add_all([first, second])
        await session.flush()
        without = Product(title="Без раздела", description="",
                          price=Decimal("100.00"), category_id=None)
        with_cat = Product(title="С разделом", description="",
                           price=Decimal("100.00"), category_id=second.id)
        session.add_all([without, with_cat])
        await session.flush()

        moved = await catalog_repo.assign_missing_product_categories(session)
        assert moved == 1
        assert without.category_id == first.id
        assert with_cat.category_id == second.id

        # повторный запуск ничего не меняет
        assert await catalog_repo.assign_missing_product_categories(session) == 0


async def test_no_categories_nothing_to_assign(db):
    async with db.session() as session:
        product = Product(title="Без разделов", description="",
                          price=Decimal("100.00"), category_id=None)
        session.add(product)
        await session.flush()
        assert await catalog_repo.assign_missing_product_categories(session) == 0
        assert product.category_id is None
