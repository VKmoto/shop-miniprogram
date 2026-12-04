"""Интеграционные HTTP-тесты `/api/*` — реальный aiohttp + настоящая Postgres.

Закрывают то, что unit-тесты не видят: сквозной путь мини-аппа (initData -> роль
-> каталог -> корзина -> заказ -> статус) через реальные хендлеры и middleware, и
реальные записи в БД (а не in-memory объекты). Скипаются без TEST_DATABASE_URL.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.parse
from decimal import Decimal

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop import config
from shop.main import create_app
from shop.api.dispatcher import Dispatcher
from shop.db.models import Base
from shop.db.session import Database
from shop.db import account_repo

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


def sign_initdata(user_id: int, token: str, first_name: str = "Аня") -> str:
    """Строит валидный initData по алгоритму TG/MAX (общий HMAC)."""
    user = json.dumps({"id": user_id, "first_name": first_name}, ensure_ascii=False)
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAH-test",
        "user": user,
    }
    data_check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    hash_ = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    parts = [f"{k}={urllib.parse.quote(v)}" for k, v in fields.items()]
    parts.append(f"hash={hash_}")
    return "&".join(parts)


BUYER = 42
OWNER = 777


@pytest_asyncio.fixture
async def client():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    app = create_app(dispatcher=Dispatcher(), database=database)
    # назначаем владельца 777 в БД
    async with database.session() as s:
        acc = await account_repo.upsert_account(s, platform="telegram", external_id=str(OWNER))
        await account_repo.set_owner(s, acc)
    async with TestClient(TestServer(app)) as c:
        yield c
    await database.dispose()


def _hdr(user_id: int) -> dict:
    return {"X-Init-Data": sign_initdata(user_id, config.TELEGRAM_BOT_TOKEN)}


async def _mk_product(client, price="120.50"):
    r = await client.post("/api/owner/products", json={
        "title": "Мёд гречишный", "description": "0,5 л", "price": price,
        "category_id": None, "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


# ---------------- auth & role
async def test_me_requires_init_data(client):
    r = await client.get("/api/me")
    assert r.status == 401
    body = await r.json()
    assert body["error"]["code"] == "auth"


async def test_me_bad_signature(client):
    r = await client.get("/api/me", headers={"X-Init-Data": "user=%7B%7D&hash=deadbeef&auth_date=1"})
    assert r.status == 401


async def test_role_buyer_vs_owner(client):
    r = await client.get("/api/me", headers=_hdr(BUYER))
    assert r.status == 200
    assert (await r.json())["role"] == "buyer"
    r = await client.get("/api/me", headers=_hdr(OWNER))
    assert (await r.json())["role"] == "owner"


# ---------------- catalog / products
async def test_owner_create_product_visible_to_buyer(client):
    pid = await _mk_product(client, "120.50")
    r = await client.get("/api/catalog", headers=_hdr(BUYER))
    assert r.status == 200
    catalog = await r.json()
    titles = [p["title"] for p in catalog["products"]]
    assert "Мёд гречишный" in titles
    prod = next(p for p in catalog["products"] if p["id"] == str(pid))
    assert prod["price"] == "120.50"   # строка, не число


async def test_buyer_cannot_use_owner_endpoints(client):
    r = await client.get("/api/owner/stats", headers=_hdr(BUYER))
    assert r.status == 403


# ---------------- cart & checkout
async def test_cart_add_and_checkout_persists(client):
    pid = await _mk_product(client, "100.00")
    r = await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 2},
                          headers=_hdr(BUYER))
    assert r.status == 200
    cart = await r.json()
    assert cart["items_count"] == 2
    assert cart["total"] == "200.00"

    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+7 900", "address": "Ленина 1", "comment": ""},
        "consent_contact": True, "attempt_id": "api-att-1",
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    order = await r.json()
    assert order["total"] == "200.00"
    number = order["order_number"]

    # заказ виден в «мои заказы»
    r = await client.get("/api/orders/mine", headers=_hdr(BUYER))
    orders = (await r.json())["orders"]
    assert any(o["number"] == number for o in orders)

    # корзина очищена
    r = await client.get("/api/cart", headers=_hdr(BUYER))
    assert (await r.json())["items_count"] == 0


async def test_checkout_persists_contact_shared_in_db(client):
    """Регресс на detached-object: согласие должно дожить до БД, а не только до in-memory."""
    pid = await _mk_product(client)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(BUYER))
    await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+7", "address": "x", "comment": ""},
        "consent_contact": True, "attempt_id": "api-consent-1",
    }, headers=_hdr(BUYER))
    # перечитываем роль СВЕЖИМ запросом — contact_shared должен быть True из БД
    r = await client.get("/api/me", headers=_hdr(BUYER))
    assert (await r.json())["contact_shared"] is True


async def test_timeline_contact_hidden_until_approved(client):
    pid = await _mk_product(client)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(BUYER))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+7", "address": "x", "comment": ""},
        "consent_contact": True, "attempt_id": "api-tl-1",
    }, headers=_hdr(BUYER))
    number = (await r.json())["order_number"]

    # до одобрения — контакта нет
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/timeline", headers=_hdr(BUYER))
    assert (await r.json())["contact"] is None

    # владелец одобряет
    r = await client.post(f"/api/owner/orders/{urllib.parse.quote(number)}/status",
                          json={"to_status": "approved"}, headers=_hdr(OWNER))
    assert r.status == 200

    # после одобрения + согласия — контакт появился
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/timeline", headers=_hdr(BUYER))
    assert (await r.json())["contact"] is not None


async def test_illegal_status_transition_rejected(client):
    pid = await _mk_product(client)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(BUYER))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+7", "address": "x", "comment": ""},
        "consent_contact": False, "attempt_id": "api-il-1",
    }, headers=_hdr(BUYER))
    number = (await r.json())["order_number"]
    # new -> shipped напрямую запрещён
    r = await client.post(f"/api/owner/orders/{urllib.parse.quote(number)}/status",
                          json={"to_status": "shipped"}, headers=_hdr(OWNER))
    assert r.status == 409
    assert (await r.json())["error"]["code"] == "illegal_transition"


async def test_checkout_idempotent_via_api(client):
    pid = await _mk_product(client, "150.00")
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(BUYER))
    payload = {"delivery": {"name": "Аня", "phone": "+7", "address": "x", "comment": ""},
               "consent_contact": False, "attempt_id": "api-dup"}
    r1 = await client.post("/api/orders/checkout", json=payload, headers=_hdr(BUYER))
    n1 = (await r1.json())["order_number"]
    r2 = await client.post("/api/orders/checkout", json=payload, headers=_hdr(BUYER))
    n2 = (await r2.json())["order_number"]
    assert n1 == n2


async def test_manual_order_via_api(client):
    pid = await _mk_product(client, "90.00")
    r = await client.post("/api/owner/orders/manual", json={
        "customer_name": "Иван", "customer_phone": "+7 911", "platform": "other",
        "source": "phone", "items": [{"product_id": int(pid), "qty": 3}], "delivery": {},
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    number = (await r.json())["order_number"]
    r = await client.get(f"/api/owner/orders/{urllib.parse.quote(number)}", headers=_hdr(OWNER))
    full = await r.json()
    assert full["total"] == "270.00"
    assert full["customer_name"] == "Иван"
