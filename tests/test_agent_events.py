"""События агентов (шина + SSE-доступ), смена статуса и песочница."""
from __future__ import annotations

import os
from urllib.parse import quote

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app
from shop.services import agent_events, agents as agents_svc

from tests.test_agent_api import _bearer, _create_agent, _enable
from tests.test_api_integration import OWNER, _hdr

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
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
    agents_svc.reset_rate_limits()
    agent_events.reset()
    async with TestClient(TestServer(app)) as c:
        yield c
    agent_events.reset()
    await database.dispose()


async def _product(client) -> str:
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Мёд", "description": "", "price": "100.00",
        "category_id": category_id, "stock": 10,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    return (await r.json())["id"]


async def _order(client, token: str, product_id: str, key: str) -> str:
    r = await client.post("/v1/orders/draft", json={
        "items": [{"product_id": product_id, "qty": 1}],
        "customer": {"name": "Тест", "phone": "+70000000000"},
        "delivery": {"kind": "pickup"},
    }, headers=_bearer(token))
    assert r.status == 200, await r.text()
    draft = await r.json()
    r = await client.post("/v1/orders", json={
        "draft_id": draft["draft_id"], "idempotency_key": key,
        "confirmation": {"by": "user"},
    }, headers=_bearer(token))
    assert r.status == 200, await r.text()
    return (await r.json())["number"]


async def test_sse_requires_auth(client):
    r = await client.get("/v1/events")
    assert r.status == 401


async def test_events_for_order_status_and_message(client):
    token, agent = await _create_agent(client, "owner")
    await _enable(client, enabled=True, owner_enabled=True)
    q = agent_events.subscribe(int(agent["id"]))
    try:
        product_id = await _product(client)
        number = await _order(client, token, product_id, "events-key")

        r = await client.post(
            f"/v1/orders/{quote(number, safe='')}/status",
            json={"to_status": "approved", "note": "подтвердил агент"},
            headers=_bearer(token),
        )
        assert r.status == 200, await r.text()
        assert (await r.json())["status"] == "approved"

        r = await client.post(
            f"/v1/orders/{quote(number, safe='')}/messages",
            json={"text": "Привет!"}, headers=_bearer(token),
        )
        assert r.status == 200, await r.text()

        events = []
        while not q.empty():
            events.append(q.get_nowait())
        types = [e["type"] for e in events]
        assert "order.created" in types
        assert "order.status" in types
        assert "message.created" in types
        status_event = next(e for e in events if e["type"] == "order.status")
        assert status_event["from_status"] == "new"
        assert status_event["to_status"] == "approved"
        assert status_event["number"] == number
        msg_event = next(e for e in events if e["type"] == "message.created")
        assert msg_event["message"]["text"] == "Привет!"
    finally:
        agent_events.unsubscribe(int(agent["id"]), q)


async def test_buyer_agent_cannot_change_status(client):
    owner_token, _ = await _create_agent(client, "owner")
    buyer_token, _ = await _create_agent(client, "buyer")
    await _enable(client, enabled=True, owner_enabled=True, buyer_enabled=True)
    product_id = await _product(client)
    number = await _order(client, owner_token, product_id, "status-owner")
    r = await client.post(
        f"/v1/orders/{quote(number, safe='')}/status",
        json={"to_status": "approved"}, headers=_bearer(buyer_token),
    )
    assert r.status == 403
    assert (await r.json())["error"]["code"] == "forbidden"


async def test_sandbox_is_isolated_and_excluded_from_stats(client):
    token, _ = await _create_agent(client, "owner")
    await _enable(client, enabled=True, owner_enabled=True, sandbox=False)
    product_id = await _product(client)
    real_number = await _order(client, token, product_id, "real-key")

    await _enable(client, sandbox=True)
    sandbox_number = await _order(client, token, product_id, "sandbox-key")

    # песочный заказ помечен и виден агенту, «реальный» — нет
    r = await client.get(f"/v1/orders/{quote(sandbox_number, safe='')}", headers=_bearer(token))
    assert r.status == 200
    assert (await r.json())["sandbox"] is True
    r = await client.get(f"/v1/orders/{quote(real_number, safe='')}", headers=_bearer(token))
    assert r.status == 404
    r = await client.post(
        f"/v1/orders/{quote(real_number, safe='')}/status",
        json={"to_status": "approved"}, headers=_bearer(token),
    )
    assert r.status == 404

    # статистика считает только реальный заказ
    r = await client.get("/api/owner/stats", headers=_hdr(OWNER))
    stats = await r.json()
    assert stats["orders_by_status"]["new"] == 1
    assert stats["revenue_total"] == "100.00"
    assert stats["by_source"].get("other") == 1

    # владелица по-прежнему видит оба заказа в списке
    r = await client.get("/api/owner/orders?limit=50", headers=_hdr(OWNER))
    numbers = {o["number"] for o in (await r.json())["orders"]}
    assert {real_number, sandbox_number} <= numbers
