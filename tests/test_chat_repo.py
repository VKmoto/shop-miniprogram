"""Интеграционные тесты чата заказа (chat_repo) против НАСТОЯЩЕЙ Postgres.

Скипаются без TEST_DATABASE_URL (в CI поднимается сервис postgres). Проверяют
то, что на моках не проверить: реальное сохранение/чтение сообщений, порядок,
отсчёт «последний ответ владелицы» и каскадное удаление вместе с заказом.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest
import pytest_asyncio

from shop.db.models import Base, Order
from shop.db import account_repo, chat_repo
from shop.db.session import Database
from shop.services import orders as orders_svc

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


async def _mk_order(database):
    """Создать заказ ПРЯМОЙ записью (без checkout) → чат пуст. Возвращает (number, id).

    Намеренно НЕ идём через orders_svc.checkout: оформление кладёт в чат системную
    карточку (проверяется отдельно в test_api_integration), а тестам chat_repo нужен
    чистый лист.
    """
    async with database.session() as s:
        acc = await account_repo.upsert_account(
            s, platform="telegram", external_id="42", display_name="Аня"
        )
        order = Order(
            number="tmp", person_id=acc.person_id, account_id=acc.id,
            platform="telegram", source="test", status="new",
            customer_name="Аня", customer_phone="+700", delivery={}, comment="",
            total=Decimal("0.00"), checkout_token="tok-chat",
        )
        s.add(order)
        await s.flush()
        order.number = f"#2026-{order.id:06d}"
        await s.flush()
        return order.number, order.id


@pytest.mark.asyncio
async def test_add_and_list_messages_in_order(db):
    _, order_id = await _mk_order(db)
    async with db.session() as s:
        await chat_repo.add_message(s, order_id, author="system", text="🧺 карточка", is_system=True)
        await chat_repo.add_message(s, order_id, author="buyer", text="здравствуйте")
        await chat_repo.add_message(s, order_id, author="owner", text="добрый день")
    async with db.session() as s:
        msgs = await chat_repo.list_messages(s, order_id)
        assert [m.author for m in msgs] == ["system", "buyer", "owner"]
        assert [m.text for m in msgs] == ["🧺 карточка", "здравствуйте", "добрый день"]
        # первое — системное
        assert msgs[0].is_system is True
        assert msgs[1].is_system is False


@pytest.mark.asyncio
async def test_last_message_is_latest(db):
    _, order_id = await _mk_order(db)
    async with db.session() as s:
        await chat_repo.add_message(s, order_id, author="buyer", text="первое")
        await chat_repo.add_message(s, order_id, author="owner", text="второе")
    async with db.session() as s:
        last = await chat_repo.last_message(s, order_id)
        assert last is not None and last.text == "второе" and last.author == "owner"


@pytest.mark.asyncio
async def test_has_messages_false_when_empty(db):
    _, order_id = await _mk_order(db)
    async with db.session() as s:
        assert await chat_repo.has_messages(s, order_id) is False
        await chat_repo.add_message(s, order_id, author="buyer", text="есть")
    async with db.session() as s:
        assert await chat_repo.has_messages(s, order_id) is True


@pytest.mark.asyncio
async def test_last_owner_reply_ignores_system(db):
    """Системная карточка НЕ считается ответом владелицы — иначе напоминание
    никогда не сработало бы (карточка есть у каждого заказа)."""
    _, order_id = await _mk_order(db)
    async with db.session() as s:
        await chat_repo.add_message(s, order_id, author="system", text="карточка", is_system=True)
    async with db.session() as s:
        # ответа владелицы нет — системное не засчитывается
        assert await chat_repo.last_owner_reply_at(s, order_id) is None
    async with db.session() as s:
        await chat_repo.add_message(s, order_id, author="owner", text="принято")
    async with db.session() as s:
        assert await chat_repo.last_owner_reply_at(s, order_id) is not None


@pytest.mark.asyncio
async def test_cascade_delete_order_removes_messages(db):
    number, order_id = await _mk_order(db)
    async with db.session() as s:
        await chat_repo.add_message(s, order_id, author="buyer", text="привет")
    async with db.session() as s:
        order = await orders_svc.get_order(s, number)
        await s.delete(order)
    async with db.session() as s:
        assert await chat_repo.has_messages(s, order_id) is False
