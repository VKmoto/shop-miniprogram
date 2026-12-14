"""Порядок медиа: reorder меняет sort_order и отражается в сериализации."""
from __future__ import annotations

import os

import pytest
import pytest_asyncio

from shop.api import serialize
from shop.db import media_repo
from shop.db.models import Base, Product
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


async def test_reorder_media_changes_catalog_order(db):
    async with db.session() as session:
        p = Product(title="Мёд", description="", price=__import__("decimal").Decimal("100.00"))
        session.add(p)
        await session.flush()
        a = await media_repo.add_media(session, p.id, kind="photo", tg_file_id="a")
        b = await media_repo.add_media(session, p.id, kind="photo", tg_file_id="b")
        c = await media_repo.add_media(session, p.id, kind="photo", tg_file_id="c")
        await session.flush()

        # по умолчанию порядок загрузки
        await session.refresh(p, ["media", "variants"])
        assert [m["id"] for m in serialize._all_media(p)] == [str(a.id), str(b.id), str(c.id)]

        await media_repo.reorder(session, p.id, [c.id, a.id, b.id])
        await session.flush()
        await session.refresh(p, ["media", "variants"])
        assert [m["id"] for m in serialize._all_media(p)] == [str(c.id), str(a.id), str(b.id)]
