"""MCP-эндпоинт: JSON-RPC поверх агентского /v1."""
from __future__ import annotations

import json
import os

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app
from shop.services import agents as agents_svc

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
    async with TestClient(TestServer(app)) as c:
        yield c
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


async def _rpc(client, token: str, method: str, params: dict | None = None, req_id: int = 1):
    return await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
        headers=_bearer(token),
    )


def _text(resp_json: dict) -> dict:
    return json.loads(resp_json["result"]["content"][0]["text"])


async def test_mcp_requires_agent_token(client):
    r = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status == 401
    assert (await r.json())["error"]["code"] == -32001


async def test_mcp_initialize_and_tools(client):
    token, _ = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)

    r = await _rpc(client, token, "initialize", {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    })
    assert r.status == 200
    data = await r.json()
    assert data["result"]["protocolVersion"] == "2025-03-26"
    assert data["result"]["capabilities"]["tools"] is not None
    assert data["result"]["serverInfo"]["name"]

    r = await _rpc(client, token, "tools/list", req_id=2)
    names = {tool["name"] for tool in (await r.json())["result"]["tools"]}
    assert names == {
        "search_catalog", "get_product", "create_draft", "create_order",
        "get_order", "list_messages", "send_message",
    }


async def test_mcp_catalog_and_order_flow(client):
    token, agent = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    product_id = await _product(client)

    r = await _rpc(client, token, "tools/call", {
        "name": "search_catalog", "arguments": {"query": "Мёд"},
    })
    result = (await r.json())["result"]
    assert result["isError"] is False
    catalog = _text({"result": result})
    assert catalog["total"] == 1
    assert catalog["products"][0]["price_from"] == {"amount": 10000, "currency": "RUB"}

    r = await _rpc(client, token, "tools/call", {
        "name": "get_product", "arguments": {"product_id": product_id},
    })
    product = _text({"result": (await r.json())["result"]})
    assert product["id"] == product_id

    r = await _rpc(client, token, "tools/call", {
        "name": "create_draft",
        "arguments": {
            "items": [{"product_id": product_id, "qty": 2}],
            "customer": {"name": "Тест", "phone": "+70000000000"},
            "delivery": {"kind": "pickup"},
        },
    })
    draft = _text({"result": (await r.json())["result"]})
    assert draft["total"] == {"amount": 20000, "currency": "RUB"}
    assert draft["require_confirmation"] is True

    r = await _rpc(client, token, "tools/call", {
        "name": "create_order",
        "arguments": {"draft_id": draft["draft_id"], "idempotency_key": "mcp-key",
                      "confirmation": {"by": "user"}},
    })
    order = _text({"result": (await r.json())["result"]})
    number = order["number"]
    assert number.startswith("#")

    r = await _rpc(client, token, "tools/call", {
        "name": "get_order", "arguments": {"number": number},
    })
    got = _text({"result": (await r.json())["result"]})
    assert got["number"] == number

    r = await _rpc(client, token, "tools/call", {
        "name": "send_message", "arguments": {"number": number, "text": "Здравствуйте!"},
    })
    sent = _text({"result": (await r.json())["result"]})
    assert sent["agent"]["id"] == agent["id"]

    r = await _rpc(client, token, "tools/call", {
        "name": "list_messages", "arguments": {"number": number},
    })
    chat = _text({"result": (await r.json())["result"]})
    assert any("Здравствуйте!" in m.get("text", "") for m in chat["messages"])


async def test_mcp_unknown_tool_is_invalid_params(client):
    token, _ = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    r = await _rpc(client, token, "tools/call", {"name": "nope", "arguments": {}})
    assert r.status == 200
    body = await r.json()
    assert body["error"]["code"] == -32602
