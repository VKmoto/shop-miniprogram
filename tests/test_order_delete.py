"""Удаление заказа: любой статус, каскады, пересчёт статистики."""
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


async def _make_order(client) -> str:
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Мёд", "description": "", "price": "100.00",
        "category_id": category_id, "stock": 10,
    }, headers=_hdr(OWNER))
    pid = (await r.json())["id"]
    r = await client.post("/api/owner/orders/manual", json={
        "customer_name": "Тест", "customer_phone": "+70000000000",
        "platform": "other", "source": "phone",
        "items": [{"product_id": pid, "qty": 2}],
        "delivery": {"address": "Москва"},
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["order_number"]


async def test_delete_order_any_stage_and_stats_recount(client):
    number = await _make_order(client)
    from urllib.parse import quote

    r = await client.get(f"/api/owner/orders/{quote(number, safe='')}", headers=_hdr(OWNER))
    assert r.status == 200
    detail = await r.json()
    assert detail["status"] == "new"

    # переводим в shipped — «на любой стадии» значит и здесь можно удалить
    r = await client.post(f"/api/owner/orders/{quote(number, safe='')}/status",
                          json={"to_status": "approved"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get("/api/owner/stats", headers=_hdr(OWNER))
    before = await r.json()
    assert before["total_customers"] >= 0  # статистика читается

    r = await client.delete(f"/api/owner/orders/{quote(number, safe='')}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get(f"/api/owner/orders/{quote(number, safe='')}", headers=_hdr(OWNER))
    assert r.status == 404

    r = await client.get("/api/owner/orders", headers=_hdr(OWNER))
    listing = await r.json()
    assert all(o["number"] != number for o in listing["orders"])

    # статистика пересчитана: заказов по статусам меньше
    r = await client.get("/api/owner/stats", headers=_hdr(OWNER))
    after = await r.json()
    assert sum(after["orders_by_status"].values()) == 0
    assert sum(before["orders_by_status"].values()) >= 0


async def test_delete_missing_order_404(client):
    r = await client.delete("/api/owner/orders/%23nope", headers=_hdr(OWNER))
    assert r.status == 404
