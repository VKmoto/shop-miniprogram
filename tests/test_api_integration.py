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
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Мёд гречишный", "description": "0,5 л", "price": price,
        "category_id": category_id, "stock": None,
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
    me = await r.json()
    assert me["contact_shared"] is True
    # и телефон прошлого заказа доступен для подстановки в форму
    assert me["last_phone"] == "+7"


async def test_delivery_phone_and_custom_labels(client):
    """Текстовый вариант доставки (Озон): свои подписи адреса/телефона и отдельный телефон."""
    options = [{
        "id": "d-ozon", "label": "Озон", "approx_price": "500.00",
        "note": "", "kind": "text",
        "address_label": "Адрес удобного ПВЗ",
        "phone_label": "Номер телефона, привязанный к личному кабинету Озон",
    }]
    r = await client.patch("/api/owner/settings", json={"delivery_options": options},
                           headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get("/api/delivery-options")
    ozon = next(o for o in await r.json() if o["id"] == "d-ozon")
    assert ozon["address_label"] == options[0]["address_label"]
    assert ozon["phone_label"] == options[0]["phone_label"]

    pid = await _mk_product(client)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1},
                      headers=_hdr(BUYER))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {
            "name": "Аня", "phone": "+7 900 000-00-00",
            "address": "ПВЗ Озон, Тверская 1", "comment": "",
            "option_id": "d-ozon",
            "delivery_phone": "+7 999 111-22-33",
            "delivery_phone_label": options[0]["phone_label"],
        },
        "consent_contact": True, "attempt_id": "api-ozon-1",
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    number = (await r.json())["order_number"]
    r = await client.get(f"/api/owner/orders/{urllib.parse.quote(number)}", headers=_hdr(OWNER))
    order = await r.json()
    assert order["delivery"]["delivery_phone"] == "+7 999 111-22-33"
    assert order["delivery"]["delivery_phone_label"] == options[0]["phone_label"]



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


# ---------------- чат заказа (продавец↔покупатель в мини-аппе)
async def _mk_order(client, *, price="100.00", attempt="chat-att-1"):
    """Товар → корзина → checkout. Возвращает номер заказа."""
    pid = await _mk_product(client, price)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(BUYER))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Аня", "phone": "+7", "address": "Ленина 1", "comment": ""},
        "consent_contact": False, "attempt_id": attempt,
    }, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    return (await r.json())["order_number"]


async def test_checkout_creates_system_card_message(client):
    """Решение владелицы: заказ создаётся СРАЗУ с чатом — первое сообщение карточка."""
    number = await _mk_order(client)
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/messages", headers=_hdr(BUYER))
    assert r.status == 200
    msgs = (await r.json())["messages"]
    assert len(msgs) == 1
    assert msgs[0]["is_system"] is True
    assert msgs[0]["author"] == "buyer"
    assert number in msgs[0]["text"]           # карточка содержит номер заказа
    assert "100.00" in msgs[0]["text"]          # и итог


async def test_chat_buyer_and_owner_exchange(client):
    number = await _mk_order(client, attempt="chat-att-2")
    # покупатель пишет
    r = await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                          json={"text": "здравствуйте"}, headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    m = await r.json()
    assert m["author"] == "buyer" and m["text"] == "здравствуйте" and m["is_system"] is False
    # владелица отвечает
    r = await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                          json={"text": "добрый день"}, headers=_hdr(OWNER))
    assert r.status == 200
    assert (await r.json())["author"] == "owner"
    # обе стороны видят всю переписку в порядке (карточка + 2 сообщения)
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/messages", headers=_hdr(OWNER))
    authors = [x["author"] for x in (await r.json())["messages"]]
    assert authors == ["buyer", "buyer", "owner"]   # системная карточка тоже author=buyer


async def test_chat_empty_message_rejected(client):
    number = await _mk_order(client, attempt="chat-att-3")
    r = await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                          json={"text": "   "}, headers=_hdr(BUYER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "empty_message"


async def test_chat_other_buyer_cannot_access(client):
    """Чужой покупатель не должен видеть и писать в чат заказа (404, как и в timeline)."""
    number = await _mk_order(client, attempt="chat-att-4")
    OTHER = 999  # другой user_id, тоже покупатель
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/messages", headers=_hdr(OTHER))
    assert r.status == 404
    r = await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                          json={"text": "влезь"}, headers=_hdr(OTHER))
    assert r.status == 404


async def test_owner_send_payment_details(client):
    """Владелица отправляет актуальные реквизиты — они падают в чат сообщением."""
    # настроим реквизит (создание делает его активным по умолчанию)
    r = await client.post("/api/owner/payment-details",
                          json={"label": "Карта", "value": "2202 **** 1234"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    number = await _mk_order(client, attempt="chat-att-pay")
    r = await client.post(f"/api/owner/orders/{urllib.parse.quote(number)}/payment-details",
                          json={}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    m = await r.json()
    assert m["author"] == "owner" and m["is_system"] is False
    assert "2202 **** 1234" in m["text"]

    # покупатель видит это сообщение в чате
    r = await client.get(f"/api/orders/{urllib.parse.quote(number)}/messages", headers=_hdr(BUYER))
    texts = [x["text"] for x in (await r.json())["messages"]]
    assert any("2202 **** 1234" in t for t in texts)


async def test_owner_send_payment_no_active_returns_400(client):
    """Без актуального реквизита — аккуратная 400, а не 500."""
    number = await _mk_order(client, attempt="chat-att-nopay")
    r = await client.post(f"/api/owner/orders/{urllib.parse.quote(number)}/payment-details",
                          json={}, headers=_hdr(OWNER))
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "no_payment_details"


async def test_chat_pushes_go_to_the_right_side(client, monkeypatch):
    """Этап 4c: сообщение покупателю → пуш владелице (to_owner=True) и наоборот."""
    import shop.api.handlers as H

    pushes: list[dict] = []

    async def _spy_notify_chat_reply(dispatcher, *, platform, chat_id, order_number,
                                     to_owner, sender=None):
        pushes.append({"platform": platform, "chat_id": chat_id,
                       "order_number": order_number, "to_owner": to_owner})
        return True

    async def _noop_notify_owner(dispatcher, database, *, platform, order_number,
                                 sender=None):
        return True

    monkeypatch.setattr(H, "notify_chat_reply", _spy_notify_chat_reply)
    monkeypatch.setattr(H, "notify_owner", _noop_notify_owner)

    number = await _mk_order(client, attempt="chat-att-push")
    assert pushes == []   # checkout-уведомление перехвачено noop'ом

    # Пишет покупатель → пуш должен уйти владелице.
    await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                      json={"text": "а когда отправите?"}, headers=_hdr(BUYER))
    assert len(pushes) == 1
    assert pushes[0]["to_owner"] is True and pushes[0]["platform"] == "telegram"

    # Отвечает владелица → пуш покупателю (в его чат: chat_id = external_id 42).
    await client.post(f"/api/orders/{urllib.parse.quote(number)}/messages",
                      json={"text": "сегодня-завтра"}, headers=_hdr(OWNER))
    assert len(pushes) == 2
    assert pushes[1]["to_owner"] is False and pushes[1]["chat_id"] == str(BUYER)

    # Реквизиты — это сообщение владелицы → снова пуш покупателю.
    await client.post("/api/owner/payment-details",
                      json={"label": "Карта", "value": "2202 0000"}, headers=_hdr(OWNER))
    await client.post(f"/api/owner/orders/{urllib.parse.quote(number)}/payment-details",
                      json={}, headers=_hdr(OWNER))
    assert len(pushes) == 3
    assert pushes[2]["to_owner"] is False and pushes[2]["chat_id"] == str(BUYER)


async def test_chat_delete_own_message(client):
    number = await _mk_order(client, attempt="chat-att-del")
    qn = urllib.parse.quote(number)

    r = await client.post(f"/api/orders/{qn}/messages",
                          json={"text": "моё сообщение"}, headers=_hdr(OWNER))
    owner_msg = await r.json()
    r = await client.post(f"/api/orders/{qn}/messages",
                          json={"text": "сообщение покупателя"}, headers=_hdr(BUYER))
    buyer_msg = await r.json()
    r = await client.get(f"/api/orders/{qn}/messages", headers=_hdr(OWNER))
    system_id = (await r.json())["messages"][0]["id"]

    # владелица удаляет своё сообщение
    r = await client.delete(f"/api/orders/{qn}/messages/{owner_msg['id']}",
                            headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get(f"/api/orders/{qn}/messages", headers=_hdr(BUYER))
    ids = [m["id"] for m in (await r.json())["messages"]]
    assert owner_msg["id"] not in ids

    # чужое и служебное удалить нельзя
    r = await client.delete(f"/api/orders/{qn}/messages/{buyer_msg['id']}",
                            headers=_hdr(OWNER))
    assert r.status == 403
    r = await client.delete(f"/api/orders/{qn}/messages/{system_id}",
                            headers=_hdr(OWNER))
    assert r.status == 400
    # покупатель удаляет своё
    r = await client.delete(f"/api/orders/{qn}/messages/{buyer_msg['id']}",
                            headers=_hdr(BUYER))
    assert r.status == 200


async def test_tracking_adds_system_message_to_chat(client):
    number = await _mk_order(client, attempt="chat-att-trk")
    qn = urllib.parse.quote(number)
    r = await client.post(f"/api/owner/orders/{qn}/tracking",
                          json={"tracking": "TRACK-123"}, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get(f"/api/orders/{qn}/messages", headers=_hdr(BUYER))
    msgs = (await r.json())["messages"]
    track_msgs = [m for m in msgs if m["is_system"] and "TRACK-123" in m["text"]]
    assert len(track_msgs) == 1
    # повторное сохранение того же номера не дублирует сообщение
    await client.post(f"/api/owner/orders/{qn}/tracking",
                      json={"tracking": "TRACK-123"}, headers=_hdr(OWNER))
    r = await client.get(f"/api/orders/{qn}/messages", headers=_hdr(BUYER))
    assert len([m for m in (await r.json())["messages"] if "TRACK-123" in m["text"]]) == 1
    # смена номера — новое служебное сообщение
    await client.post(f"/api/owner/orders/{qn}/tracking",
                      json={"tracking": "TRACK-456"}, headers=_hdr(OWNER))
    r = await client.get(f"/api/orders/{qn}/messages", headers=_hdr(BUYER))
    texts = [m["text"] for m in (await r.json())["messages"]]
    assert any("TRACK-456" in t for t in texts)
    assert any("TRACK-123" in t for t in texts)


async def test_owner_paid_checkbox_persists_and_is_hidden_from_buyer(client):
    number = await _mk_order(client, attempt="chat-att-paid")
    qn = urllib.parse.quote(number)
    r = await client.get(f"/api/owner/orders/{qn}", headers=_hdr(OWNER))
    order = await r.json()
    assert order["paid"] is False
    r = await client.patch(f"/api/owner/orders/{qn}/paid", json={"paid": True},
                           headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get(f"/api/owner/orders/{qn}", headers=_hdr(OWNER))
    assert (await r.json())["paid"] is True
    # покупатель не видит флаг и не может его менять
    r = await client.get(f"/api/orders/{qn}/timeline", headers=_hdr(BUYER))
    assert "paid" not in await r.json()
    r = await client.patch(f"/api/owner/orders/{qn}/paid", json={"paid": False},
                           headers=_hdr(BUYER))
    assert r.status == 403


# ---------------- owner stats (регрессия: раньте period=total, repeat=0, clients=new)
async def _order_as(client, uid: int, *, price: str, attempt: str) -> str:
    """Товар → корзина → checkout от произвольного покупателя; вернуть номер заказа."""
    pid = await _mk_product(client, price)
    await client.post("/api/cart/add", json={"product_id": int(pid), "qty": 1}, headers=_hdr(uid))
    r = await client.post("/api/orders/checkout", json={
        "delivery": {"name": "Иван", "phone": "+7", "address": "Мира 2", "comment": ""},
        "consent_contact": False, "attempt_id": attempt,
    }, headers=_hdr(uid))
    assert r.status == 200, await r.text()
    return (await r.json())["order_number"]


async def test_owner_stats_counts_clients_repeat_and_period(client):
    """Выручка за период ≠ общая; клиенты/повторные считаются по аккаунтам, а не «new»."""
    from datetime import datetime, timedelta, timezone as dt_timezone
    from sqlalchemy import select
    from shop.db.models import Order

    OTHER_UID = 999
    # заказ1 (BUYER) — потом сдвинем его в прошлое; заказ2 (BUYER) — повторный; заказ3 (OTHER).
    await _order_as(client, BUYER, price="100.00", attempt="st-att-1")
    await _order_as(client, BUYER, price="100.00", attempt="st-att-2")
    await _order_as(client, OTHER_UID, price="100.00", attempt="st-att-3")

    # Самый первый заказ (BUYER, заказ1) переносим на 40 дней назад — он выпадет из «30 дней».
    db = Database(TEST_URL)
    async with db.session() as s:
        first = (await s.execute(select(Order).order_by(Order.id).limit(1))).scalar_one()
        first.created_at = datetime.now(dt_timezone.utc) - timedelta(days=40)
        await s.commit()
    await db.dispose()

    r = await client.get("/api/owner/stats", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    st = await r.json()
    # Три заказа по 100 → всего 300; за 30 дней — только заказ2+заказ3 = 200.
    assert st["revenue_total"] == "300.00"
    assert st["revenue_period"] == "200.00"
    assert st["revenue_period"] != st["revenue_total"]   # суть бага: period не копия total
    # Клиенты — 2 уникальных аккаунта (BUYER + OTHER); один покупатель брал дважды → повторный.
    assert st["total_customers"] == 2
    assert st["repeat_customers"] == 1
