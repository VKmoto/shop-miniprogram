"""Интеграционные тесты promo_repo против НАСТОЯЩЕЙ Postgres (skipif без TEST_DATABASE_URL).

Реальные CRUD-операции на JSONB (targets) и уникальности code — то, что на моках
не проверить: перезапись JSONB целиком, уникальная колонка кода, точечный
update_target по chat_id.
"""
from __future__ import annotations

import os

import pytest
import pytest_asyncio

from shop.db import promo_repo
from shop.db.models import Base, PromoMessage
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


# ------------------------------------------------------------------ код
def test_generate_code_format():
    code = promo_repo.generate_code()
    assert code.startswith("promo_")
    assert len(code) == len("promo_") + 8
    # два вызова дают разные коды (атрибуция не должна сталкиваться)
    assert promo_repo.generate_code() != promo_repo.generate_code()


# ------------------------------------------------------------------ CRUD
async def test_create_get_get_by_code(db):
    async with db.session() as s:
        p = await promo_repo.create(
            s, code="promo_abc12345", text="Заходите за мёдом!",
            targets=[{"platform": "max", "chat_id": "c1", "pinned": True}],
        )
        assert p.id is not None
        assert p.code == "promo_abc12345"
        assert p.is_active is True

    async with db.session() as s:
        got = await promo_repo.get(s, p.id)
        assert got is not None and got.text == "Заходите за мёдом!"
        by_code = await promo_repo.get_by_code(s, "promo_abc12345")
        assert by_code is not None and by_code.id == p.id
        # по пустому/чужому коду — None
        assert await promo_repo.get_by_code(s, "") is None
        assert await promo_repo.get_by_code(s, "promo_zzz") is None


async def test_code_unique(db):
    async with db.session() as s:
        await promo_repo.create(s, code="promo_dup", text="раз")
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        async with db.session() as s:
            await promo_repo.create(s, code="promo_dup", text="два")


async def test_list_all_and_only_active(db):
    async with db.session() as s:
        await promo_repo.create(s, code="promo_a1", text="активное", is_active=True)
        await promo_repo.create(s, code="promo_a2", text="выключено", is_active=False)
    async with db.session() as s:
        all_rows = await promo_repo.list_all(s)
        assert {r.code for r in all_rows} == {"promo_a1", "promo_a2"}
        active = await promo_repo.list_all(s, only_active=True)
        assert [r.code for r in active] == ["promo_a1"]


async def test_update_fields(db):
    async with db.session() as s:
        p = await promo_repo.create(s, code="promo_up1", text="старый")
    async with db.session() as s:
        ok = await promo_repo.update(s, p.id, text="новый", is_active=False,
                                     cover_media_id=None)
        assert ok is True
    async with db.session() as s:
        got = await promo_repo.get(s, p.id)
        assert got.text == "новый" and got.is_active is False


async def test_update_unknown_field_raises(db):
    async with db.session() as s:
        p = await promo_repo.create(s, code="promo_up2", text="x")
    async with db.session() as s:
        with pytest.raises(ValueError):
            await promo_repo.update(s, p.id, bogus="нет такого поля")


async def test_update_missing_returns_false(db):
    async with db.session() as s:
        assert await promo_repo.update(s, 999999, text="x") is False


async def test_set_targets_replaces_jsonb(db):
    async with db.session() as s:
        p = await promo_repo.create(
            s, code="promo_t1", text="t",
            targets=[{"platform": "max", "chat_id": "old", "pinned": True}],
        )
    async with db.session() as s:
        ok = await promo_repo.set_targets(s, p.id, [
            {"platform": "max", "chat_id": "new1", "pinned": True},
            {"platform": "max", "chat_id": "new2", "pinned": False},
        ])
        assert ok is True
    async with db.session() as s:
        got = await promo_repo.get(s, p.id)
        chats = [t["chat_id"] for t in got.targets]
        assert chats == ["new1", "new2"]   # old полностью заменён


async def test_update_target_partial(db):
    async with db.session() as s:
        p = await promo_repo.create(
            s, code="promo_t2", text="t",
            targets=[
                {"platform": "max", "chat_id": "c1", "message_id": None, "pinned": False},
                {"platform": "max", "chat_id": "c2", "message_id": None, "pinned": False},
            ],
        )
    async with db.session() as s:
        ok = await promo_repo.update_target(s, p.id, chat_id="c1",
                                            message_id="mid-1", pinned=True)
        assert ok is True
    async with db.session() as s:
        got = await promo_repo.get(s, p.id)
        c1 = next(t for t in got.targets if t["chat_id"] == "c1")
        c2 = next(t for t in got.targets if t["chat_id"] == "c2")
        assert c1["message_id"] == "mid-1" and c1["pinned"] is True
        assert c2["message_id"] is None and c2["pinned"] is False   # не тронут


async def test_update_target_missing_chat(db):
    async with db.session() as s:
        p = await promo_repo.create(
            s, code="promo_t3", text="t",
            targets=[{"platform": "max", "chat_id": "c1", "pinned": True}],
        )
    async with db.session() as s:
        assert await promo_repo.update_target(s, p.id, chat_id="nope", pinned=True) is False


async def test_delete(db):
    async with db.session() as s:
        p = await promo_repo.create(s, code="promo_del", text="t")
    async with db.session() as s:
        assert await promo_repo.delete(s, p.id) is True
    async with db.session() as s:
        assert await promo_repo.get(s, p.id) is None
        assert await promo_repo.delete(s, p.id) is False
