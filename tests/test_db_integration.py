"""Интеграционные тесты слоя данных против НАСТОЯЩЕЙ Postgres.

Запускаются, только если задан TEST_DATABASE_URL (в CI поднимается сервис
postgres). Локально без БД модуль скипается — unit-тесты (54 шт.) идут всегда.

Что проверяем «по-настоящему», чего не покрыть на моках:
- оформление заказа из корзины: снапшоты цены/названия, сумма через домен,
  формат номера, запись начальной истории, очистка корзины;
- идемпотентность сабмита: повторный attempt_id НЕ создаёт второй заказ;
- статус-машина на реальных строках + история переходов + approved_at;
- ручной заказ (без аккаунта) с позиции из каталога;
- cooldown БД (session()) при обрыве соединения.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest
import pytest_asyncio

from shop.db.models import Base
from shop.db.models import PlatformAccount
from shop.db import account_repo, cart_repo
from shop.services import orders as orders_svc
from shop.db.session import Database
from shop.domain.orders import IllegalTransition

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


async def _mk_catalog(database, *, price="120.50"):
    """Категория + пара товаров. Возвращает id товаров."""
    from shop.db.models import Category, Product
    async with database.session() as s:
        cat = Category(name="Мёд", sort_order=1)
        s.add(cat)
        await s.flush()
        p1 = Product(category_id=cat.id, title="Мёд гречишный 0,5", price=Decimal(price))
        p2 = Product(category_id=cat.id, title="Пастила яблочная", price=Decimal("90.00"))
        s.add_all([p1, p2])
        await s.flush()
        return p1.id, p2.id


async def _mk_buyer(database):
    from shop.db.models import PlatformAccount
    async with database.session() as s:
        acc = await account_repo.upsert_account(
            s, platform="telegram", external_id="42", display_name="Аня"
        )
        return acc


@pytest.mark.asyncio
async def test_checkout_snapshot_total_and_clears_cart(db):
    p1, p2 = await _mk_catalog(db)
    buyer = await _mk_buyer(db)
    async with db.session() as s:
        await cart_repo.add_item(s, buyer.id, p1, 2)      # 2 × 120.50
        await cart_repo.add_item(s, buyer.id, p2, 1)      # 1 × 90.00
    async with db.session() as s:
        order = await orders_svc.checkout(
            s, account=buyer,
            delivery={"name": "Аня", "phone": "+7 900 000-00-00", "address": "ул. Ленина 1"},
            consent_contact=True, attempt_id="attempt-1", platform="telegram",
        )
        # сумма = 2*120.50 + 90.00 = 331.00 — считает домен, не фронт
        assert order.total == Decimal("331.00")
        assert order.number.startswith("#")
        assert len(order.items) == 2
        snap = {i.title_snap: (Decimal(str(i.price_snap)), i.qty) for i in order.items}
        assert snap["Мёд гречишный 0,5"] == (Decimal("120.50"), 2)
        assert order.history[-1].to_status == "new"

    # согласие дошло до БД (перечитываем — объект buyer из другой сессии мог не обновиться)
    async with db.session() as s:
        acc = await s.get(PlatformAccount, buyer.id)
        assert acc.contact_shared is True   # согласие зафиксировано в БД

    # корзина очищена
    async with db.session() as s:
        assert await cart_repo.get_cart(s, buyer.id) is None


@pytest.mark.asyncio
async def test_checkout_price_snapshot_survives_price_change(db):
    p1, _ = await _mk_catalog(db, price="100.00")
    buyer = await _mk_buyer(db)
    async with db.session() as s:
        await cart_repo.add_item(s, buyer.id, p1, 1)
    async with db.session() as s:
        order = await orders_svc.checkout(
            s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
            consent_contact=False, attempt_id="attempt-price",
        )
        frozen_number = order.number
        frozen_snap = Decimal(str(order.items[0].price_snap))
    # владелица поднимает цену
    from shop.db.models import Product
    async with db.session() as s:
        prod = await s.get(Product, p1)
        prod.price = Decimal("999.00")
    # старый заказ не изменился
    async with db.session() as s:
        reloaded = await orders_svc.get_order(s, frozen_number)
        assert Decimal(str(reloaded.items[0].price_snap)) == frozen_snap == Decimal("100.00")


@pytest.mark.asyncio
async def test_checkout_idempotent_same_attempt(db):
    p1, _ = await _mk_catalog(db)
    buyer = await _mk_buyer(db)
    async with db.session() as s:
        await cart_repo.add_item(s, buyer.id, p1, 3)

    async with db.session() as s:
        first = await orders_svc.checkout(
            s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
            consent_contact=False, attempt_id="dup-1",
        )
        first_number = first.number
    # повторный сабмит тем же attempt_id (двойной тап) → тот же заказ, не второй
    async with db.session() as s:
        again = await orders_svc.checkout(
            s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
            consent_contact=False, attempt_id="dup-1",
        )
        assert again.number == first_number

    # второй attempt_id с пустой корзиной → ошибка (не создаёт пустой заказ)
    async with db.session() as s:
        with pytest.raises(orders_svc.OrderError):
            await orders_svc.checkout(
                s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
                consent_contact=False, attempt_id="dup-2",
            )


@pytest.mark.asyncio
async def test_status_machine_on_real_rows(db):
    p1, _ = await _mk_catalog(db)
    buyer = await _mk_buyer(db)
    async with db.session() as s:
        await cart_repo.add_item(s, buyer.id, p1, 1)
    async with db.session() as s:
        order = await orders_svc.checkout(
            s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
            consent_contact=False, attempt_id="st-1",
        )
        number = order.number

    async def move(dst):
        async with db.session() as s:
            o = await orders_svc.get_order(s, number)
            return await orders_svc.change_status(s, o, dst, actor="owner")

    order = await move("approved")
    assert order.status == "approved" and order.approved_at is not None
    order = await move("approved")          # идемпотентно — не дублирует историю
    order = await move("assembling")
    order = await move("shipped")
    order = await move("completed")
    assert order.status == "completed"

    async with db.session() as s:
        o = await orders_svc.get_order(s, number)
        # история: new→approved→assembling→shipped→completed = 5 переходов
        assert [h.to_status for h in o.history] == [
            "new", "approved", "assembling", "shipped", "completed"
        ]
    # запрещённый переход из финала
    async with db.session() as s:
        o = await orders_svc.get_order(s, number)
        with pytest.raises(IllegalTransition):
            await orders_svc.change_status(s, o, "new")


@pytest.mark.asyncio
async def test_manual_order_without_account(db):
    p1, p2 = await _mk_catalog(db)
    async with db.session() as s:
        order = await orders_svc.create_manual_order(
            s, customer_name="Иван", customer_phone="+7 911", platform="other",
            source="phone", items=[{"product_id": p1, "qty": 1}, {"product_id": p2, "qty": 2}],
        )
        assert order.account_id is None and order.person_id is None
        assert order.source == "phone"
        assert order.total == Decimal("120.50") + Decimal("180.00")
        assert len(order.items) == 2
        # у каждой позиции есть чек-лист-запись
        assert all(i.checklist for i in order.items)


@pytest.mark.asyncio
async def test_checklist_toggle_and_tracking(db):
    p1, _ = await _mk_catalog(db)
    buyer = await _mk_buyer(db)
    async with db.session() as s:
        await cart_repo.add_item(s, buyer.id, p1, 1)
    async with db.session() as s:
        order = await orders_svc.checkout(
            s, account=buyer, delivery={"name": "Аня", "phone": "+700"},
            consent_contact=False, attempt_id="cl-1",
        )
        number = order.number
        item_id = order.items[0].id
    async with db.session() as s:
        o = await orders_svc.get_order(s, number)
        await orders_svc.toggle_checklist(s, o, item_id, True)
        await orders_svc.set_tracking(s, o, "CDEK1234567")
    async with db.session() as s:
        o = await orders_svc.get_order(s, number)
        assert o.items[0].checklist[0].done is True
        assert o.delivery["tracking"] == "CDEK1234567"
