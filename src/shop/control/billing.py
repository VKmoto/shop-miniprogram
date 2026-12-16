"""Биллинг хостера: тарифы, подписка, счета и ручная оплата.

Режимы магазина (tenant.billing_mode):
  free     — бесплатно, счета не выставляются;
  monthly  — помесячно, сумма = plan.price_month, период = календарный месяц;
  yearly   — за год, сумма = plan.price_month × 12 × 0.90 (скидка 10 %),
             период = календарный год.
"""
from __future__ import annotations

import calendar
import secrets
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.control.models import Invoice, Payment, Plan, Subscription, Tenant

BILLING_MODES = ("free", "monthly", "yearly")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def add_month(value: datetime) -> datetime:
    """Календарный месяц вперёд (последний день месяца — по числу дней)."""
    year = value.year + (1 if value.month == 12 else 0)
    month = 1 if value.month == 12 else value.month + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def add_year(value: datetime) -> datetime:
    result = value
    for _ in range(12):
        result = add_month(result)
    return result


def _period_end(mode: str, value: datetime) -> datetime:
    return add_year(value) if mode == "yearly" else add_month(value)


def _amount(mode: str, plan: Plan):
    if mode == "yearly":
        # 12 месяцев со скидкой 10 %.
        return (plan.price_month * Decimal("12") * Decimal("0.90")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    if mode == "monthly":
        return plan.price_month
    return plan.price_month * Decimal("0")


def _invoice_number(slug: str) -> str:
    return f"INV-{slug}-{datetime.now(timezone.utc):%Y%m}-{secrets.token_hex(3)}"


async def _create_open_invoice(
    session: AsyncSession, tenant: Tenant, subscription: Subscription, plan: Plan,
    *, due_at: datetime, mode: str, description: str = "",
) -> Invoice:
    invoice = Invoice(
        tenant_id=tenant.id,
        subscription_id=subscription.id,
        number=_invoice_number(tenant.slug),
        amount=_amount(mode, plan),
        currency=plan.currency or "RUB",
        status="open",
        due_at=due_at,
        provider="manual",
        description=description or (
            f"Подписка «{plan.name}» ({'год' if mode == 'yearly' else 'месяц'}), "
            f"период до {due_at:%d.%m.%Y}"
        ),
    )
    session.add(invoice)
    await session.flush()
    return invoice


async def assign_plan(
    session: AsyncSession, tenant: Tenant, plan: Plan, *, now: Optional[datetime] = None,
    mode: str = "monthly",
) -> Subscription:
    """Назначить тариф и режим оплаты; при платном режиме выставить счёт."""
    if mode not in BILLING_MODES:
        raise ValueError("неизвестный режим оплаты")
    now = now or utcnow()
    was_mode = tenant.billing_mode or "free"
    tenant.plan_id = plan.id
    tenant.billing_mode = mode
    subscription = await session.scalar(
        select(Subscription).where(Subscription.tenant_id == tenant.id).order_by(Subscription.id.desc())
    )
    if subscription is None:
        subscription = Subscription(tenant_id=tenant.id, plan_id=plan.id)
        session.add(subscription)
        await session.flush()

    if mode == "free":
        # Бесплатный режим: закрываем незакрытые счета и снимаем период оплаты.
        open_invoices = list((await session.scalars(
            select(Invoice).where(Invoice.subscription_id == subscription.id, Invoice.status == "open")
        )).all())
        for invoice in open_invoices:
            invoice.status = "void"
        subscription.plan_id = plan.id
        subscription.status = "free"
        subscription.period_start = None
        subscription.period_end = None
        subscription.grace_until = None
        await session.flush()
        return subscription

    open_invoice = await session.scalar(
        select(Invoice).where(
            Invoice.subscription_id == subscription.id, Invoice.status == "open"
        ).order_by(Invoice.id.desc())
    )
    reset_period = (
        subscription.status not in ("active", "past_due")
        or was_mode != mode
        or subscription.period_end is None
        or subscription.period_end <= now
    )
    if reset_period:
        # Смена режима/новый период: старые открытые счета закрываем.
        old_open = list((await session.scalars(
            select(Invoice).where(Invoice.subscription_id == subscription.id, Invoice.status == "open")
        )).all())
        for invoice in old_open:
            invoice.status = "void"
        subscription.plan_id = plan.id
        subscription.status = "active"
        subscription.period_start = now
        subscription.period_end = _period_end(mode, now)
        subscription.grace_until = None
        open_invoice = None
    else:
        subscription.plan_id = plan.id
        subscription.status = "active"
    if open_invoice is None:
        await _create_open_invoice(
            session, tenant, subscription, plan, due_at=subscription.period_end, mode=mode,
        )
    elif open_invoice.amount != _amount(mode, plan):
        open_invoice.amount = _amount(mode, plan)
        open_invoice.currency = plan.currency or "RUB"
        open_invoice.description = (
            f"Подписка «{plan.name}» ({'год' if mode == 'yearly' else 'месяц'}), "
            f"период до {subscription.period_end:%d.%m.%Y}"
        )
    await session.flush()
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
        tenant_id=invoice.tenant_id, invoice_id=invoice.id,
        amount=invoice.amount, currency=invoice.currency or "RUB",
        status="succeeded", provider="manual", paid_at=now,
        payload={"actor": actor},
    ))
    subscription = await session.get(Subscription, invoice.subscription_id) if invoice.subscription_id else None
    tenant = await session.get(Tenant, invoice.tenant_id)
    if subscription is None or tenant is None:
        return None
    plan = await session.get(Plan, subscription.plan_id) if subscription.plan_id else None
    if plan is None:
        return None
    mode = tenant.billing_mode or "monthly"
    base = subscription.period_end or now
    if base < now:
        base = now
    subscription.period_end = _period_end(mode, base)
    subscription.status = "active"
    if tenant.status == "suspended":
        tenant.status = "active"
        tenant.suspended_at = None
    existing = await session.scalar(
        select(Invoice).where(
            Invoice.subscription_id == subscription.id, Invoice.status == "open"
        ).order_by(Invoice.id.desc())
    )
    if existing is None:
        await _create_open_invoice(
            session, tenant, subscription, plan, due_at=subscription.period_end, mode=mode,
            description=f"Подписка «{plan.name}», период до {subscription.period_end:%d.%m.%Y}",
        )
    return subscription


async def billing_overview(session: AsyncSession):
    """Планы + подписки/счета для панели (простые dict-структуры)."""
    plans = list((await session.scalars(select(Plan).order_by(Plan.id))).all())
    subscriptions = list((await session.scalars(select(Subscription).order_by(Subscription.id.desc()))).all())
    invoices = list((await session.scalars(select(Invoice).order_by(Invoice.id.desc()))).all())
    return plans, subscriptions, invoices
