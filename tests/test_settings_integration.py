"""Настройки владельца: единица напоминания сохраняется и не «сбрасывается».

Прод-жалоба: выбранное «дней» постоянно возвращалось к «часам». Тест проверяет
сквозной путь PATCH → БД → GET через настоящий aiohttp и Postgres.
"""
from __future__ import annotations

from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.db.models import Base
from shop.db.session import Database

from tests.test_api_integration import _hdr, OWNER, TEST_URL  # переиспользуем фикстуры

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


@pytest_asyncio.fixture
async def client():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    from shop.main import create_app
    from shop.db import account_repo

    app = create_app(dispatcher=Dispatcher(), database=database)
    async with database.session() as s:
        acc = await account_repo.upsert_account(s, platform="telegram", external_id=str(OWNER))
        await account_repo.set_owner(s, acc)
    async with TestClient(TestServer(app)) as c:
        yield c
    await database.dispose()


async def test_reminder_unit_days_survives_reload(client):
    """PATCH «дней» → GET отдаёт «дней» (а не «часов»)."""
    r = await client.patch("/api/owner/settings", json={
        "reminder_value": 2,
        "reminder_unit": "days",
        "retention_days": 30,
    }, headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get("/api/owner/settings", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    data = await r.json()
    assert data["reminder_unit"] == "days"
    assert data["reminder_value"] == 2


async def test_reminder_unit_can_switch_back_to_hours(client):
    await client.patch("/api/owner/settings", json={"reminder_unit": "days"},
                       headers=_hdr(OWNER))
    await client.patch("/api/owner/settings", json={"reminder_unit": "hours"},
                       headers=_hdr(OWNER))
    r = await client.get("/api/owner/settings", headers=_hdr(OWNER))
    assert (await r.json())["reminder_unit"] == "hours"


async def test_reminder_job_uses_saved_unit(client):
    """Интервал напоминания читается из настроек, а не из дефолта."""
    from shop.jobs.reminder import get_reminder_interval

    await client.patch("/api/owner/settings", json={
        "reminder_value": 3, "reminder_unit": "days",
    }, headers=_hdr(OWNER))

    db = Database(TEST_URL)
    try:
        async with db.session() as s:
            value, unit = await get_reminder_interval(s)
    finally:
        await db.dispose()
    assert (value, unit) == (3, "days")


async def test_delivery_options_roundtrip(client):
    """Варианты доставки возвращаются как сохранены (с kind)."""
    opts = [{"id": "d1", "label": "Курьер", "approx_price": "300.00",
             "note": "по городу", "kind": "text"}]
    r = await client.patch("/api/owner/settings", json={"delivery_options": opts},
                           headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get("/api/owner/settings", headers=_hdr(OWNER))
    assert (await r.json())["delivery_options"] == opts


async def test_palette_default_is_warm(client):
    """Без настройки палитра по умолчанию — «тёплая натуральная»."""
    r = await client.get("/api/owner/settings", headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    assert (await r.json())["palette"] == "warm"


async def test_palette_roundtrip(client):
    """Выбранная палитра сохраняется и возвращается."""
    r = await client.patch("/api/owner/settings", json={"palette": "rose"},
                           headers=_hdr(OWNER))
    assert r.status == 200, await r.text()
    r = await client.get("/api/owner/settings", headers=_hdr(OWNER))
    assert (await r.json())["palette"] == "rose"


async def test_palette_rejects_unknown(client):
    """Неизвестная палитра отвергается с 400."""
    r = await client.patch("/api/owner/settings", json={"palette": "neon"},
                           headers=_hdr(OWNER))
    assert r.status == 400, await r.text()
    data = await r.json()
    assert data["error"]["code"] == "bad_request"


async def test_palette_reaches_index_html(client):
    """Регрессия: выбранная палитра должна попадать в index.html (data-palette).

    Баг: static_app читал БД по строковому ключу вместо AppKey → KeyError,
    проглоченный except'ом, и index.html всегда отдавался с дефолтной палитрой.
    """
    r = await client.get("/app/", headers=_hdr(OWNER))
    assert r.status == 200
    assert "data-palette" not in await r.text()  # дефолт warm — атрибута нет

    r = await client.patch("/api/owner/settings", json={"palette": "rose"},
                           headers=_hdr(OWNER))
    assert r.status == 200, await r.text()

    r = await client.get("/app/", headers=_hdr(OWNER))
    assert r.status == 200
    assert 'data-palette="rose"' in await r.text()
