"""Интеграционный тест биллинга хостера на PostgreSQL (CI)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from shop.control.billing import add_month, add_year, assign_plan, mark_invoice_paid
from shop.control.billing_worker import BillingWorker
from shop.control.models import ControlBase, Invoice, Payment, Subscription, Tenant
from shop.control.registry import create_plan
from shop.db.session import Database

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
    yield database
    await database.dispose()


def test_add_month_handles_month_end():
    assert add_month(datetime(2026, 1, 31, tzinfo=timezone.utc)).month == 2
    assert add_month(datetime(2026, 1, 31, tzinfo=timezone.utc)).day == 28


async def test_assign_and_pay_invoice_extends_subscription(db):
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    async with db.session() as session:
        tenant = Tenant(slug="linda", name="Linda", subdomain="linda", status="active")
        session.add(tenant)
        plan = await create_plan(
            session, code="start", name="Старт", price_month="990",
            features={"agent_api": False},
        )
        await session.flush()
        subscription = await assign_plan(session, tenant, plan, now=now)
        assert subscription.plan_id == plan.id
        assert subscription.period_end == add_month(now)
        invoice = await session.scalar(
            select(Invoice).where(Invoice.subscription_id == subscription.id)
        )
        assert invoice is not None and invoice.status == "open"
        assert invoice.amount == 990
        invoice_id = invoice.id

    async with db.session() as session:
        invoice = await session.get(Invoice, invoice_id)
        subscription = await session.get(Subscription, invoice.subscription_id)
        old_end = subscription.period_end
        new_sub = await mark_invoice_paid(session, invoice)
        assert new_sub is not None
        assert invoice.status == "paid"
        assert new_sub.period_end == add_month(old_end)
        assert new_sub.status == "active"
        payment = await session.scalar(select(Payment).where(Payment.invoice_id == invoice.id))
        assert payment is not None and payment.status == "succeeded"
        invoices = list((await session.scalars(
            select(Invoice).where(Invoice.subscription_id == new_sub.id).order_by(Invoice.id)
        )).all())
        assert len(invoices) == 2
        assert invoices[-1].status == "open"


def test_add_year():
    assert add_year(datetime(2026, 12, 16, tzinfo=timezone.utc)).year == 2027


async def test_free_and_yearly_modes(db):
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    async with db.session() as session:
        tenant = Tenant(slug="linda", name="Linda", subdomain="linda", status="active")
        session.add(tenant)
        plan = await create_plan(session, code="start", name="Старт", price_month="1000")
        await session.flush()
        sub = await assign_plan(session, tenant, plan, now=now, mode="free")
        assert tenant.billing_mode == "free"
        assert sub.status == "free"
        assert await session.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id)) is None
        sub = await assign_plan(session, tenant, plan, now=now, mode="yearly")
        assert tenant.billing_mode == "yearly"
        assert sub.period_end == add_year(now)
        invoice = await session.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id))
        assert invoice is not None
        assert invoice.amount == 10800
        assert invoice.status == "open"


async def test_billing_worker_warnings_and_suspension(db, monkeypatch):
    monkeypatch.setenv("CONTROL_DATABASE_URL", TEST_URL)
    base = datetime(2026, 12, 16, tzinfo=timezone.utc)
    async with db.session() as session:
        tenant = Tenant(slug="linda", name="Linda", subdomain="linda", status="active")
        session.add(tenant)
        plan = await create_plan(session, code="start", name="Старт", price_month="1000")
        await session.flush()
        await assign_plan(session, tenant, plan, now=base, mode="monthly")
        invoice = await session.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id))
        due = invoice.due_at
        invoice_id = invoice.id

    worker = BillingWorker(runtime=None)
    result = await worker.tick(now=due - timedelta(days=2))
    assert result["notices"] == 1 and result["suspended"] == 0
    async with db.session() as session:
        assert (await session.get(Invoice, invoice_id)).warning_3d_at is not None
    result = await worker.tick(now=due - timedelta(hours=12))
    assert result["notices"] == 1
    async with db.session() as session:
        assert (await session.get(Invoice, invoice_id)).warning_24h_at is not None
    result = await worker.tick(now=due + timedelta(minutes=1))
    assert result["suspended"] == 1
    async with db.session() as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.id == (await session.get(Invoice, invoice_id)).tenant_id))
        assert tenant.status == "suspended"

