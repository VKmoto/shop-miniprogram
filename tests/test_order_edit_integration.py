"""Правка состава заказа владелицей: добавить/убрать позицию, изменить количество.

Прод-запрос: покупатель в чате просит дослать товар или убрать то, чего нет на
складе. Правим существующий заказ, а не создаём новый.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from urllib.parse import quote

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


async def _product(client, title: str, price: str) -> str:
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": title, "description": "", "price": price,
        "category_id": category_id, "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


async def _order_with_one_item(client, attempt: str = "edit-att-1") -> str:
    pid = await _product(client, "Мёд", "450.00")
    await client.post("/api/cart/add", json={"items": [
        {"product_id": pid, "qty": 1},
    ]}, headers=_hdr(BUYER))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+79990000000", "address": "Тверь"},
        "consent_contact": True, "attempt_id": attempt,
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    return (await r.json())["order_number"]


async def _get_order(client, number: str) -> dict:
    r = await client.get(f"/api/owner/orders/{quote(number, safe='')}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return await r.json()


async def test_owner_adds_item_to_existing_order(client):
    number = await _order_with_one_item(client)
    bread = await _product(client, "Хлеб", "120.00")

    r = await client.post(
        f"/api/owner/orders/{quote(number, safe='')}/items",
        json={"product_id": bread, "qty": 2}, headers=_hdr(OWNER),
    )
    assert r.status == 200, await r.text()
    order = await r.json()
    titles = [i["title_snap"] for i in order["items"]]
    assert sorted(titles) == ["Мёд", "Хлеб"]
    # 450 + 2 × 120 = 690
    assert order["total"] == "690.00"

    # покупатель видит изменённый заказ (у него меняется состав и сумма в чате/заказе)
    r = await client.get(
        f"/api/orders/{quote(number, safe='')}/timeline", headers=_hdr(BUYER),
    )
    assert r.status == 200, await r.text()
    r = await client.get("/api/orders/mine", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    mine = (await r.json())["orders"]
    assert any(o["total"] == "690.00" for o in mine)


async def test_owner_changes_qty_and_removes_item(client):
    number = await _order_with_one_item(client, attempt="edit-att-2")
    order = await _get_order(client, number)
    item_id = order["items"][0]["id"]

    r = await client.patch(
        f"/api/owner/orders/{quote(number, safe='')}/items/{item_id}",
        json={"qty": 3}, headers=_hdr(OWNER),
    )
    assert r.status == 200, await r.text()
    assert (await r.json())["total"] == "1350.00"      # 3 × 450

    r = await client.delete(
        f"/api/owner/orders/{quote(number, safe='')}/items/{item_id}",
        headers=_hdr(OWNER),
    )
    assert r.status == 200, await r.text()
    order = await r.json()
    assert order["items"] == []
    assert order["total"] == "0.00"


async def test_cannot_edit_shipped_order(client):
    number = await _order_with_one_item(client, attempt="edit-att-3")
    # доводим до «Отправлен»
    for to in ("approved", "assembling", "shipped"):
        r = await client.post(
            f"/api/owner/orders/{quote(number, safe='')}/status",
            json={"to_status": to}, headers=_hdr(OWNER),
        )
        assert r.status == 200, await r.text()

    bread = await _product(client, "Хлеб", "120.00")
    r = await client.post(
        f"/api/owner/orders/{quote(number, safe='')}/items",
        json={"product_id": bread, "qty": 1}, headers=_hdr(OWNER),
    )
    assert r.status == 400
    # сообщение в JSON приходит с \u-экранированием, поэтому сравниваем по смыслу
    body = await r.json()
    assert "до отправки" in body["error"]["message"]


async def test_order_change_is_visible_in_chat_as_system_message(client):
    number = await _order_with_one_item(client, attempt="edit-att-4")
    bread = await _product(client, "Хлеб", "120.00")
    await client.post(
        f"/api/owner/orders/{quote(number, safe='')}/items",
        json={"product_id": bread, "qty": 1}, headers=_hdr(OWNER),
    )
    r = await client.get(f"/api/orders/{quote(number, safe='')}/messages",
                        headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    texts = [m["text"] for m in (await r.json())["messages"]]
    assert any("Заказ изменён" in t for t in texts)
