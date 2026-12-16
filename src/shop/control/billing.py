"""Биллинг хостера: тарифы, подписка, помесячные счета и ручная оплата."""
from __future__ import annotations

import calendar
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.control.models import Invoice, Payment, Plan, Subscription, Tenant


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def add_month(value: datetime) -> datetime:
    """Календарный месяц вперёд (последний день месяца — по числу дней)."""
    year = value.year + (1 if value.month == 12 else 0)
    month = 1 if value.month == 12 else value.month + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _invoice_number(slug: str) -> str:
    return f"INV-{slug}-{datetime.now(timezone.utc):%Y%m}-{secrets.token_hex(3)}"


async def _create_open_invoice(
    session: AsyncSession, tenant: Tenant, subscription: Subscription, plan: Plan,
    *, due_at: datetime, description: str = "",
) -> Invoice:
    invoice = Invoice(
        tenant_id=tenant.id,
        subscription_id=subscription.id,
        number=_invoice_number(tenant.slug),
        amount=plan.price_month,
        currency=plan.currency or "RUB",
        status="open",
        due_at=due_at,
        provider="manual",
        description=description or f"Подписка «{plan.name}», период до {due_at:%d.%m.%Y}",
    )
    session.add(invoice)
    await session.flush()
    return invoice


async def assign_plan(
    session: AsyncSession, tenant: Tenant, plan: Plan, *, now: Optional[datetime] = None
) -> Subscription:
    """Назначить тариф, создать подписку на месяц и первый счёт."""
    now = now or utcnow()
    tenant.plan_id = plan.id
    subscription = await session.scalar(
        select(Subscription).where(Subscription.tenant_id == tenant.id).order_by(Subscription.id.desc())
    )
    if subscription is None:
        subscription = Subscription(
            tenant_id=tenant.id,
            plan_id=plan.id,
            status="active",
            period_start=now,
            period_end=add_month(now),
            auto_renew=True,
        )
        session.add(subscription)
        await session.flush()
    else:
        subscription.plan_id = plan.id
        subscription.status = "active"
        if subscription.period_end is None or subscription.period_end <= now:
            subscription.period_start = now
            subscription.period_end = add_month(now)
        await session.flush()
    open_invoice = await session.scalar(
        select(Invoice).where(
            Invoice.subscription_id == subscription.id,
            Invoice.status == "open",
        ).order_by(Invoice.id.desc())
    )
    if open_invoice is None:
        await _create_open_invoice(session, tenant, subscription, plan, due_at=subscription.period_end)
    return subscription


async def mark_invoice_paid(
    session: AsyncSession, invoice: Invoice, *, actor: str = "admin"
) -> Optional[Invoice]:
    """Отметить счёт оплаченным, продлить подписку и выставить следующий счёт."""
    if invoice.status == "paid":
        return None
    now = utcnow()
    invoice.status = "paid"
    invoice.paid_at = now
    invoice.provider = invoice.provider or "manual"
    session.add(Payment(
        tenant_id=invoice.tenant_id,
        invoice_id=invoice.id,
        amount=invoice.amount,
        currency=invoice.currency or "RUB",
        status="succeeded",
        provider="manual",
        paid_at=now,
        payload={"actor": actor},
    ))
    subscription = await session.get(Subscription, invoice.subscription_id) if invoice.subscription_id else None
    tenant = await session.get(Tenant, invoice.tenant_id)
    if subscription is None or tenant is None:
        return None
    plan = await session.get(Plan, subscription.plan_id) if subscription.plan_id else None
    if plan is None:
        return None
    base = subscription.period_end or now
    if base < now:
        base = now
    subscription.period_end = add_month(base)
    subscription.status = "active"
    if tenant.status == "suspended":
        tenant.status = "active"
        tenant.suspended_at = None
    # Следующий счёт — только если открытого ещё нет.
    existing = await session.scalar(
        select(Invoice).where(
            Invoice.subscription_id == subscription.id,
            Invoice.status == "open",
        ).order_by(Invoice.id.desc())
    )
    if existing is None:
        await _create_open_invoice(
            session, tenant, subscription, plan, due_at=subscription.period_end,
            description=f"Подписка «{plan.name}», период до {subscription.period_end:%d.%m.%Y}",
        )
    return subscription


async def billing_overview(session: AsyncSession):
    """Планы + подписки/счета для панели (простые dict-структуры)."""
    plans = list((await session.scalars(select(Plan).order_by(Plan.id))).all())
    subscriptions = list((await session.scalars(select(Subscription).order_by(Subscription.id.desc()))).all())
    invoices = list((await session.scalars(select(Invoice).order_by(Invoice.id.desc()))).all())
    return plans, subscriptions, invoices
