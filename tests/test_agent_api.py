"""Agent API (`/v1`): доступ, тумблеры владельца, каталог.

Ветка feature/agent-api. Проверяем главное:
- по умолчанию агенты выключены (никакой публичный доступ «сам собой»);
- тумблеры типов работают независимо;
- токен показывается один раз, в БД только хеш;
- отозванный токен сразу перестаёт работать;
- деньги в v1 — копейки.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db import account_repo
from shop.db.models import Base
from shop.db.session import Database
from shop.main import create_app
from shop.services import agents as agents_svc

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


async def _create_agent(client, kind: str = "buyer") -> tuple[str, dict]:
    r = await client.post("/api/owner/agents", json={"name": "Тест", "kind": kind},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    payload = await r.json()
    return payload["token"], payload


async def _enable(client, **flags) -> None:
    r = await client.patch("/api/owner/agents/settings", json=flags, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_agents_disabled_by_default(client):
    token, _ = await _create_agent(client)
    r = await client.get("/v1/meta", headers=_bearer(token))
    assert r.status == 403
    assert (await r.json())["error"]["code"] == "agents_disabled"


async def test_unknown_token_unauthorized(client):
    await _enable(client, enabled=True, buyer_enabled=True)
    r = await client.get("/v1/meta", headers=_bearer("agt_nope"))
    assert r.status == 401


async def test_buyer_agent_can_read_catalog_but_kind_toggle_respected(client):
    token, _ = await _create_agent(client, "buyer")
    await _enable(client, enabled=True, buyer_enabled=True)
    r = await client.get("/v1/meta", headers=_bearer(token))
    assert r.status == 200, await r.text()
    meta = await r.json()
    assert meta["agent"]["kind"] == "buyer"
    assert "orders:write" in meta["agent"]["scopes"]
    assert meta["money_format"] == "integer_minor_units"

    # выключили именно покупательских — доступ пропадает
    await _enable(client, buyer_enabled=False)
    r = await client.get("/v1/meta", headers=_bearer(token))
    assert r.status == 403
    assert (await r.json())["error"]["code"] == "kind_disabled"


async def test_owner_agent_toggle_independent(client):
    token, _ = await _create_agent(client, "owner")
    await _enable(client, enabled=True, owner_enabled=True)
    r = await client.get("/v1/meta", headers=_bearer(token))
    assert r.status == 200
    assert (await r.json())["agent"]["kind"] == "owner"


async def test_revoked_token_stops_working(client):
    token, agent = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    assert (await client.get("/v1/meta", headers=_bearer(token))).status == 200

    r = await client.delete(f"/api/owner/agents/{agent['id']}", headers=_hdr(OWNER))
    assert r.status == 200
    r = await client.get("/v1/meta", headers=_bearer(token))
    assert r.status == 401


async def test_token_shown_once_and_stored_hashed(client):
    token, agent = await _create_agent(client)
    assert token.startswith("agt_")
    r = await client.get("/api/owner/agents", headers=_hdr(OWNER))
    listing = await r.json()
    entry = next(a for a in listing["agents"] if a["id"] == agent["id"])
    assert "token" not in entry
    assert entry["hint"].startswith(token[:8])


async def test_v1_catalog_money_in_kopeks(client):
    token, _ = await _create_agent(client)
    await _enable(client, enabled=True, buyer_enabled=True)
    r = await client.post("/api/owner/categories", json={"name": "Мёд"},
                          headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    category_id = (await r.json())["id"]
    r = await client.post("/api/owner/products", json={
        "title": "Мёд", "description": "", "price": "120.50",
        "category_id": category_id, "stock": 3,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get("/v1/catalog", headers=_bearer(token))
    assert r.status == 200, await r.text()
    data = await r.json()
    assert data["total"] == 1
    item = data["products"][0]
    assert item["price_from"] == {"amount": 12050, "currency": "RUB"}
    assert item["stock"] == 3


async def test_openapi_is_valid_json(client):
    r = await client.get("/v1/openapi.json")
    assert r.status == 200
    spec = await r.json()
    assert spec["openapi"].startswith("3.1")
    assert "/v1/catalog" in spec["paths"]
