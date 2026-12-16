"""Каталог порциями: страницы, поиск и фильтр по разделу на сервере."""
from __future__ import annotations

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app

from tests.test_api_integration import _hdr, BUYER, OWNER, TEST_URL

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


async def _make_products(client, count: int) -> list[str]:
    r = await client.post("/api/owner/categories", json={"name": "Товары"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    ids = []
    for i in range(count):
        r = await client.post("/api/owner/products", json={
            "title": f"Товар {i:02d}", "description": "", "price": "100.00",
            "category_id": category_id, "stock": 5,
        }, headers=_hdr(OWNER))
        assert r.status == 200, await r.text()
        ids.append((await r.json())["id"])
    return ids


async def test_catalog_is_paged(client):
    await _make_products(client, 5)

    r = await client.get("/api/catalog?limit=2&offset=0", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    first = await r.json()
    assert len(first["products"]) == 2
    assert first["total"] == 5
    assert first["has_more"] is True
    assert first["categories"] is not None  # на первой странице приходят разделы

    r = await client.get("/api/catalog?limit=2&offset=4", headers=_hdr(BUYER))
    last = await r.json()
    assert len(last["products"]) == 1
    assert last["has_more"] is False


async def test_catalog_search_on_server(client):
    await _make_products(client, 3)
    r = await client.get("/api/catalog?q=Товар 01", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    data = await r.json()
    assert [p["title"] for p in data["products"]] == ["Товар 01"]
    assert data["total"] == 1


async def test_catalog_category_filter(client):
    r = await client.post("/api/owner/categories", json={"name": "Мёд"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    cat = (await r.json())["id"]
    r = await client.post("/api/owner/categories", json={"name": "Чай"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    other = (await r.json())["id"]
    for title, cat_id in (("Мёд липовый", cat), ("Чай", other)):
        await client.post("/api/owner/products", json={
            "title": title, "description": "", "price": "100.00",
            "category_id": cat_id, "stock": 5,
        }, headers=_hdr(OWNER))

    r = await client.get(f"/api/catalog?category_id={cat}", headers=_hdr(BUYER))
    data = await r.json()
    assert [p["title"] for p in data["products"]] == ["Мёд липовый"]
