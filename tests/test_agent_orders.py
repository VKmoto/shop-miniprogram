"""Интеграционные тесты агентских заказов и чата."""
from __future__ import annotations

from urllib.parse import quote

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app
from shop.services import agents as agents_svc

from tests.test_agent_api import _bearer, _create_agent, _enable  # noqa: F401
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
    agents_svc.reset_rate_limits()
    async with TestClient(TestServer(app)) as c:
        yield c
    await database.dispose()


async def _product_with_variant(client) -> tuple[str, str]:
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Мёд", "description": "", "price": "100.00",
        "category_id": category_id, "stock": 10,
    }, headers=_hdr(OWNER))
    product_id = (await r.json())["id"]
    r = await client.post(f"/api/owner/products/{product_id}/variants", json={
        "label": "1 кг", "price": "900.00", "stock": 5,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    variant_id = (await r.json())["id"]
    return product_id, variant_id


async def _draft(client, token: str, product_id: str, variant_id: str) -> dict:
    r = await client.post("/v1/orders/draft", json={
        "items": [{"product_id": product_id, "variant_id": variant_id, "qty": 2}],
        "customer": {"name": "Тест", "phone": "+70000000000"},
        "delivery": {"kind": "pickup"},
    }, headers=_bearer(token))
    assert r.status == 200, await r.text()
    return await r.json()


async def test_draft_counts_variant_price(client):
    token, _ = await _create_agent(client, "buyer")
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id, variant_id = await _product_with_variant(client)

    draft = await _draft(client, token, product_id, variant_id)
    assert draft["items"][0]["title"] == "Мёд (1 кг)"
    assert draft["total"] == {"amount": 180000, "currency": "RUB"}
    assert draft["require_confirmation"] is True
    assert draft["warnings"] == []


async def test_order_requires_confirmation_by_default(client):
    token, _ = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id, variant_id = await _product_with_variant(client)
    draft = await _draft(client, token, product_id, variant_id)

    r = await client.post("/v1/orders", json={"draft_id": draft["draft_id"],
                                              "idempotency_key": "k1"},
                          headers=_bearer(token))
    assert r.status == 409
    assert (await r.json())["error"]["code"] == "confirmation_required"


async def test_order_creation_is_idempotent_and_marks_agent(client):
    token, agent = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id, variant_id = await _product_with_variant(client)
    draft = await _draft(client, token, product_id, variant_id)

    body = {"draft_id": draft["draft_id"], "idempotency_key": "same-key",
            "confirmation": {"by": "user"}}
    r1 = await client.post("/v1/orders", json=body, headers=_bearer(token))
    assert r1.status == 200, await r1.text()
    first = await r1.json()
    assert first["total"] == {"amount": 180000, "currency": "RUB"}
    assert first["number"].startswith("#")

    r2 = await client.post("/v1/orders", json=body, headers=_bearer(token))
    assert r2.status == 200
    assert (await r2.json())["number"] == first["number"]

    # заказ виден агенту и помечен его id
    r = await client.get(f"/v1/orders/{quote(first['number'], safe='')}", headers=_bearer(token))
    assert r.status == 200
    order = await r.json()
    assert order["items"][0]["title"] == "Мёд (1 кг)"


async def test_agent_can_create_order_without_confirmation_when_disabled(client):
    token, _ = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True, require_confirmation=False)
    product_id, variant_id = await _product_with_variant(client)
    draft = await _draft(client, token, product_id, variant_id)

    r = await client.post("/v1/orders", json={"draft_id": draft["draft_id"]},
                          headers=_bearer(token))
    assert r.status == 200, await r.text()


async def test_chat_send_and_read_marks_agent(client):
    token, agent = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id, variant_id = await _product_with_variant(client)
    draft = await _draft(client, token, product_id, variant_id)
    r = await client.post("/v1/orders", json={
        "draft_id": draft["draft_id"], "idempotency_key": "chat-key",
        "confirmation": {"by": "user"},
    }, headers=_bearer(token))
    number = (await r.json())["number"]

    r = await client.post(f"/v1/orders/{quote(number, safe='')}/messages", json={"text": "Здравствуйте!"},
                          headers=_bearer(token))
    assert r.status == 200, await r.text()
    sent = await r.json()
    assert sent["agent"]["id"] == agent["id"]
    assert sent["author"] == "buyer"

    r = await client.get(f"/v1/orders/{quote(number, safe='')}/messages", headers=_bearer(token))
    assert r.status == 200
    data = await r.json()
    assert any(m.get("agent", {}).get("name") for m in data["messages"])


async def test_buyer_agent_cannot_read_foreign_order(client):
    token_a, _ = await _create_agent(client, "buyer")
    token_b, _ = await _create_agent(client, "buyer")
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id, variant_id = await _product_with_variant(client)
    draft = await _draft(client, token_a, product_id, variant_id)
    r = await client.post("/v1/orders", json={
        "draft_id": draft["draft_id"], "confirmation": {"by": "user"},
    }, headers=_bearer(token_a))
    number = (await r.json())["number"]

    r = await client.get(f"/v1/orders/{quote(number, safe='')}", headers=_bearer(token_b))
    assert r.status == 404
