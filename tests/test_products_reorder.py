"""Порядок товаров: перестановка сохраняется и видна в каталоге."""
from __future__ import annotations

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app

from tests.test_api_integration import OWNER, _hdr

TEST_URL = __import__("os").environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


@pytest_asyncio.fixture
async def client():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    app = create_app(dispatcher=Dispatcher(), database=database)
    async with database.session() as s:
        acc = await account_repo.upsert_account(s, platform="telegram", external_id=str(OWNER))
        await account_repo.set_owner(s, acc)
    async with TestClient(TestServer(app)) as c:
        yield c
    await database.dispose()


async def _create(client, title: str) -> str:
    r = await client.post("/api/owner/categories", json={"name": "Товары"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": title, "description": "", "price": "100.00",
        "category_id": category_id, "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


async def test_reorder_persists_and_catalog_follows(client):
    ids = [await _create(client, f"Товар {i}") for i in range(3)]

    # новый товар встаёт в конец
    r = await client.get("/api/owner/products", headers=_hdr(OWNER))
    listing = await r.json()
    assert [p["id"] for p in listing][-3:] == ids

    # переставляем: третий, первый, второй
    new_order = [ids[2], ids[0], ids[1]]
    r = await client.post("/api/owner/products/reorder", json={"ids": new_order},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get("/api/owner/products", headers=_hdr(OWNER))
    listing = await r.json()
    assert [p["id"] for p in listing][:3] == new_order

    # каталог — тот же порядок
    r = await client.get("/api/catalog?limit=10", headers=_hdr(OWNER))
    catalog = await r.json()
    assert [p["id"] for p in catalog["products"]] == new_order
