"""Р¤РѕС‚Рѕ С€Р°РїРєРё РјР°РіР°Р·РёРЅР°: РЅР°СЃС‚СЂРѕР№РєР° С‡РёС‚Р°РµС‚СЃСЏ РІСЃРµРјРё, РјРµРЅСЏРµС‚СЃСЏ РІР»Р°РґРµР»РёС†РµР№.

РЎР°Рј Р°РїР»РѕР°Рґ С…РѕРґРёС‚ РІ РјРµСЃСЃРµРЅРґР¶РµСЂ (РµРіРѕ С‚РµСЃС‚РёСЂСѓРµРј РІ CI С‚РѕР»СЊРєРѕ РЅР° СѓСЂРѕРІРЅРµ Р±РёР·РЅРµСЃ-Р»РѕРіРёРєРё),
РїРѕСЌС‚РѕРјСѓ РїСЂРѕРІРµСЂСЏРµРј С‡С‚РµРЅРёРµ РЅР°СЃС‚СЂРѕР№РєРё, СЃР±СЂРѕСЃ Рё С‚Рѕ, С‡С‚Рѕ Р±РёС‚РѕРµ РјРµРґРёР° РЅРµ РѕС‚РґР°С‘С‚СЃСЏ.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.api.handlers import DB_KEY
from shop.db import account_repo, media_repo
from shop.db.models import Base, ProductMedia, Setting
from shop.db.session import Database
from shop.main import create_app

from tests.test_api_integration import _hdr, BUYER, OWNER, TEST_URL

pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL РЅРµ Р·Р°РґР°РЅ")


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


async def test_default_is_null(client):
    r = await client.get("/api/header-photo", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    assert (await r.json())["url"] is None


async def test_stored_photo_is_served(client):
    database = client.server.app[DB_KEY]
    async with database.session() as s:
        media = await media_repo.add_media(
            s, None, "photo", tg_file_id="fid", sort_order=0,
        )
        s.add(Setting(key="settings", value={"header_media_id": int(media.id)}))
        await s.flush()
        media_id = int(media.id)

    r = await client.get("/api/header-photo", headers=_hdr(BUYER))
    assert r.status == 200, await r.text()
    assert (await r.json())["url"] == f"/media/{media_id}"

    # РїРѕРєСѓРїР°С‚РµР»СЋ С‚РѕР¶Рµ РІРёРґРЅРѕ (С€Р°РїРєР° РµСЃС‚СЊ РЅР° РІСЃРµС… СЃС‚СЂР°РЅРёС†Р°С…, РІРєР»СЋС‡Р°СЏ РµРіРѕ)
    r = await client.get("/api/header-photo", headers=_hdr(OWNER))
    assert (await r.json())["url"] == f"/media/{media_id}"


async def test_broken_photo_falls_back_to_default(client):
    database = client.server.app[DB_KEY]
    async with database.session() as s:
        media = await media_repo.add_media(s, None, "photo", tg_file_id="fid")
        s.add(Setting(key="settings", value={"header_media_id": int(media.id)}))
        await s.flush()
        media_id = int(media.id)
        row = await s.get(ProductMedia, media_id)
        row.is_broken = True

    r = await client.get("/api/header-photo", headers=_hdr(BUYER))
    assert (await r.json())["url"] is None


async def test_owner_can_reset(client):
    database = client.server.app[DB_KEY]
    async with database.session() as s:
        media = await media_repo.add_media(s, None, "photo", tg_file_id="fid")
        s.add(Setting(key="settings", value={"header_media_id": int(media.id)}))
        await s.flush()

    r = await client.delete("/api/owner/header-photo", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    assert (await r.json())["url"] is None

    r = await client.get("/api/header-photo", headers=_hdr(BUYER))
    assert (await r.json())["url"] is None


async def test_buyer_cannot_change_photo(client):
    r = await client.delete("/api/owner/header-photo", headers=_hdr(BUYER))
    assert r.status in (403, 401)

