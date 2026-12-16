"""Фасовки сквозь поток: товар → фасовки → корзина → заказ (реальные API+Postgres)."""
from __future__ import annotations

import urllib.parse
from urllib.parse import quote

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db.models import Base
from shop.db.session import Database
from shop.db import account_repo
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


async def _product_with_variants(client) -> tuple[str, str, str]:
    r = await client.post("/api/owner/categories", json={"name": "Шоколад"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Шоколад ручной работы", "description": "", "price": "350.00",
        "category_id": category_id, "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    pid = (await r.json())["id"]

    ids = []
    for label, price in (("100 г", "350.00"), ("1 кг", "2800.00")):
        r = await client.post(f"/api/owner/products/{pid}/variants", json={
            "label": label, "price": price, "stock": 10,
        }, headers=_hdr(OWNER))
        assert r.status == 200, await r.text()
        ids.append((await r.json())["id"])
    return pid, ids[0], ids[1]


async def test_catalog_shows_price_from_and_variants(client):
    pid, v100, _ = await _product_with_variants(client)

    r = await client.get("/api/catalog", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    card = next(p for p in (await r.json())["products"] if p["id"] == pid)
    assert card["has_variants"] is True
    assert card["price"] == "350.00"
    # быстрый «+» в каталоге добавляет именно самую дешёвую фасовку,
    # чтобы в корзине была видна её подпись (а не только цена)
    assert card["default_variant_id"] == v100
    r = await client.post("/api/cart/add", json={
        "product_id": pid, "variant_id": card["default_variant_id"], "qty": 1,
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    cart = await r.json()
    assert cart["items"][0]["variant_label"] == "100 г"

    r = await client.get(f"/api/product/{pid}", headers=_hdr(BUYER))
    product = await r.json()
    assert [v["label"] for v in product["variants"]] == ["100 г", "1 кг"]


async def test_cart_accepts_two_variants_of_same_product(client):
    pid, v100, v1kg = await _product_with_variants(client)

    # пачка позиций одним запросом — так набирает покупатель
    r = await client.post("/api/cart/add", json={"items": [
        {"product_id": pid, "variant_id": v100, "qty": 2},
        {"product_id": pid, "variant_id": v1kg, "qty": 1},
    ]}, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    cart = await r.json()
    assert len(cart["items"]) == 2
    # 2 × 350 + 1 × 2800
    assert cart["total"] == "3500.00"
    labels = sorted(i["variant_label"] for i in cart["items"])
    assert labels == sorted(["100 г", "1 кг"])


async def test_checkout_keeps_variant_in_snapshot(client):
    pid, v100, v1kg = await _product_with_variants(client)
    await client.post("/api/cart/add", json={"items": [
        {"product_id": pid, "variant_id": v100, "qty": 1},
        {"product_id": pid, "variant_id": v1kg, "qty": 1},
    ]}, headers=_hdr(BUYER))

    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+79990000000", "address": "Тверь"},
        "consent_contact": True, "attempt_id": "var-att-1",
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    number = (await r.json())["order_number"]

    r = await client.get(f"/api/owner/orders/{quote(number, safe='')}",
                         headers=_hdr(OWNER))
    order = await r.json()
    titles = sorted(i["title_snap"] for i in order["items"])
    assert titles == ["Шоколад ручной работы · 1 кг", "Шоколад ручной работы · 100 г"]
    prices = sorted(i["price_snap"] for i in order["items"])
    assert prices == ["2800.00", "350.00"]


async def test_owner_product_get_returns_variants(client):
    pid, v100, v1kg = await _product_with_variants(client)
    r = await client.get(f"/api/owner/products/{pid}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    data = await r.json()
    assert [v["id"] for v in data["variants"]] == [v100, v1kg]
    assert data["variants"][0]["price"] == "350.00"
