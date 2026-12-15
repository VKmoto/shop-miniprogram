"""Интеграция разделов/подразделов — реальный aiohttp + настоящая Postgres.

Покрывает решение владелицы: вложенные подразделы из мини-аппа (глубина не
ограничена), переименование, удаление раздела вместе с подразделами и товарами.
Отдельно — регрессия FK-бага: удаление товара/раздела, когда товар лежит у
кого-то в корзине (cart_items.product_id без ondelete). Скипается без
TEST_DATABASE_URL.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.parse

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

BUYER = 42
OWNER = 777


def _sign(user_id: int, token: str) -> str:
    user = json.dumps({"id": user_id, "first_name": "Аня"}, ensure_ascii=False)
    fields = {"auth_date": str(int(time.time())), "query_id": "AAH-cat", "user": user}
    data_check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    hash_ = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    parts = [f"{k}={urllib.parse.quote(v)}" for k, v in fields.items()]
    parts.append(f"hash={hash_}")
    return "&".join(parts)


def _hdr(user_id: int) -> dict:
    return {"X-Init-Data": _sign(user_id, config.TELEGRAM_BOT_TOKEN)}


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


async def _mk_cat(client, name: str, parent_id=None) -> str:
    r = await client.post("/api/owner/categories",
                          json={"name": name, "parent_id": parent_id, "emoji": ""},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


async def _mk_product(client, title: str, category_id, price="100.00") -> str:
    r = await client.post("/api/owner/products",
                          json={"title": title, "description": "", "price": price,
                                "category_id": category_id, "stock": None},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


# --------------------------------------------------------------- вложенность
async def test_three_level_nesting_from_miniapp(client):
    """Владелица собирает 3 уровня тем же API, что дёргает мини-апп."""
    root = await _mk_cat(client, "Мёд")
    child = await _mk_cat(client, "Цветочный", parent_id=root)
    grand = await _mk_cat(client, "Акациевый", parent_id=child)

    r = await client.get("/api/owner/categories", headers=_hdr(OWNER))
    assert r.status == 200
    tree = await r.json()
    assert tree[0]["id"] == root
    assert tree[0]["children"][0]["id"] == child
    assert tree[0]["children"][0]["children"][0]["id"] == grand


async def test_create_requires_existing_parent(client):
    r = await client.post("/api/owner/categories",
                          json={"name": "Сирота", "parent_id": 999999, "emoji": ""},
                          headers=_hdr(OWNER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "bad_request"


async def test_create_requires_name(client):
    r = await client.post("/api/owner/categories",
                          json={"name": "  ", "parent_id": None, "emoji": ""},
                          headers=_hdr(OWNER))
    assert r.status == 400


# --------------------------------------------------------------- переименование
async def test_rename_and_emoji(client):
    cid = await _mk_cat(client, "Старое имя")
    r = await client.patch(f"/api/owner/categories/{cid}",
                           json={"name": "Травы", "emoji": "🌿"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    tree = await (await client.get("/api/owner/categories", headers=_hdr(OWNER))).json()
    node = next(c for c in tree if c["id"] == cid)
    assert node["name"] == "Травы"
    assert node["emoji"] == "🌿"


async def test_rename_empty_name_rejected(client):
    cid = await _mk_cat(client, "Есть имя")
    r = await client.patch(f"/api/owner/categories/{cid}", json={"name": "  "},
                           headers=_hdr(OWNER))
    assert r.status == 400


async def test_rename_missing_404(client):
    r = await client.patch("/api/owner/categories/999999", json={"name": "Х"},
                           headers=_hdr(OWNER))
    assert r.status == 404


# --------------------------------------------------------------- product_count
async def test_product_count_per_category(client):
    cid = await _mk_cat(client, "Шоколад")
    await _mk_product(client, "Плитка 1", cid)
    await _mk_product(client, "Плитка 2", cid)
    tree = await (await client.get("/api/owner/categories", headers=_hdr(OWNER))).json()
    node = next(c for c in tree if c["id"] == cid)
    assert node["product_count"] == 2


# --------------------------------------------------------------- удаление
async def test_delete_category_removes_subtree_and_products(client):
    root = await _mk_cat(client, "Травы")
    child = await _mk_cat(client, "Чайные", parent_id=root)
    await _mk_product(client, "Иван-чай", child)     # товар в подразделе

    r = await client.delete(f"/api/owner/categories/{root}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["ok"] is True
    assert body["deleted_products"] == 1

    # разделов и товара больше нет
    assert (await (await client.get("/api/owner/categories", headers=_hdr(OWNER))).json()) == []
    prods = await (await client.get("/api/owner/products", headers=_hdr(OWNER))).json()
    assert prods == []


async def test_delete_category_with_product_in_cart(client):
    """Регрессия FK-бага: товар раздела лежит у покупателя в корзине."""
    cid = await _mk_cat(client, "Мёд")
    pid = await _mk_product(client, "Гречишный", cid)
    # покупатель кладёт товар в корзину
    r = await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 2},
                          headers=_hdr(BUYER))
    assert r.status == 200

    # удаление раздела с товаром в корзине не должно падать на FK
    r = await client.delete(f"/api/owner/categories/{cid}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    assert (await r.json())["deleted_products"] == 1

    # корзина покупателя стала пустой (позиция вычищена)
    cart = await (await client.get("/api/cart", headers=_hdr(BUYER))).json()
    assert cart["items_count"] == 0


async def test_delete_product_with_cart_item(client):
    """Тот же FK-баг для одиночного товара из карточки."""
    cid = await _mk_cat(client, "Пастила")
    pid = await _mk_product(client, "Пастила", cid)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1},
                      headers=_hdr(BUYER))
    r = await client.delete(f"/api/owner/products/{pid}", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    cart = await (await client.get("/api/cart", headers=_hdr(BUYER))).json()
    assert cart["items_count"] == 0


async def test_product_creation_requires_category(client):
    r = await client.post("/api/owner/products", json={
        "title": "Без раздела", "description": "", "price": "100.00",
        "category_id": None, "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "category_required"

    r = await client.post("/api/owner/products", json={
        "title": "Чужой раздел", "description": "", "price": "100.00",
        "category_id": "999999", "stock": None,
    }, headers=_hdr(OWNER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "bad_category"


async def test_product_cannot_lose_category(client):
    cid = await _mk_cat(client, "Мёд")
    pid = await _mk_product(client, "Липовый", cid)
    r = await client.patch(f"/api/owner/products/{pid}",
                           json={"category_id": None}, headers=_hdr(OWNER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "category_required"


async def test_buyer_cannot_touch_categories(client):
    r = await client.post("/api/owner/categories", json={"name": "Хак"},
                          headers=_hdr(BUYER))
    assert r.status == 403
    r = await client.delete("/api/owner/categories/1", headers=_hdr(BUYER))
    assert r.status == 403
