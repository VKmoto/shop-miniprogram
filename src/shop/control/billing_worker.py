"""Billing worker: напоминания за 3 дня/24 часа и автоотключение при неоплате."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select

from shop.control.db import control_database
from shop.control.models import Invoice, Subscription, Tenant
from shop.kit.i18n import t
from shop.tenant_runtime import TenantContext, tenant_scope

logger = logging.getLogger("shop.billing")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BillingWorker:
    def __init__(self, runtime: Any = None, *, poll_interval: float = 60.0) -> None:
        self.runtime = runtime
        self.poll_interval = poll_interval

    async def tick(self, now: Optional[datetime] = None) -> dict[str, int]:
        current = now or utcnow()
        notices: list[tuple[str, str, datetime, Any]] = []
        suspended = 0
        database = control_database()
        try:
            async with database.session() as session:
                rows = (await session.execute(
                    select(Invoice, Subscription, Tenant)
                    .join(Subscription, Subscription.id == Invoice.subscription_id)
                    .join(Tenant, Tenant.id == Invoice.tenant_id)
                    .where(
                        Invoice.status == "open",
                        Invoice.due_at.is_not(None),
                        Subscription.status.in_(("active", "past_due")),
                    )
                )).all()
                for invoice, subscription, tenant in rows:
                    due = invoice.due_at
                    if due is None:
                        continue
                    if due <= current:
                        if tenant.status == "active":
                            tenant.status = "suspended"
                            tenant.suspended_at = current
                        subscription.status = "suspended"
                        suspended += 1
                    elif due <= current + timedelta(hours=24):
                        if invoice.warning_24h_at is None:
                            invoice.warning_24h_at = current
                            notices.append((str(tenant.id), "24h", due, tenant))
                    elif due <= current + timedelta(days=3):
                        if invoice.warning_3d_at is None:
                            invoice.warning_3d_at = current
                            notices.append((str(tenant.id), "3d", due, tenant))
        finally:
            await database.dispose()

        sent = 0
        if self.runtime is not None and notices:
            try:
                contexts = await self.runtime.active_contexts()
                by_id = {c.tenant_id: c for c in contexts}
            except Exception:  # noqa: BLE001
                logger.exception("billing: не удалось получить контексты магазинов для уведомлений")
                by_id = {}
            for tenant_id, kind, due, tenant in notices:
                ctx = by_id.get(tenant_id)
                if ctx is None:
                    logger.warning("billing: магазин %s недоступен для уведомления", tenant.slug)
                    continue
                try:
                    await self._send_owner_notice(ctx, kind, due)
                    sent += 1
                except Exception:  # noqa: BLE001 — платёжное состояние уже зафиксировано
                    logger.exception("billing: не удалось отправить напоминание %s", tenant.slug)
        return {"notices": len(notices), "sent": sent, "suspended": suspended}

    async def _send_owner_notice(self, ctx: TenantContext, kind: str, due: datetime) -> None:
        from shop.messengers.max import MaxAdapter
        from shop.messengers.telegram import TelegramAdapter

        date_text = due.strftime("%d.%m.%Y")
        if kind == "24h":
            text = t("billing.warning_24h", name=ctx.name, date=date_text)
        else:
            text = t("billing.warning_3d", name=ctx.name, date=date_text)
        async with tenant_scope(ctx):
            if ctx.telegram_token and ctx.telegram_owner_id:
                adapter = TelegramAdapter(token=ctx.telegram_token)
                try:
                    await adapter.send_text(str(ctx.telegram_owner_id), text)
                finally:
                    await adapter.close()
            if ctx.max_token and ctx.max_owner_id:
                adapter = MaxAdapter(token=ctx.max_token)
                try:
                    await adapter.send_text(f"u:{ctx.max_owner_id}", text)
                finally:
                    await adapter.close()

    async def run_forever(self) -> None:
        while True:
            try:
                result = await self.tick()
                if any(result.values()):
                    logger.info("billing tick: %s", result)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("billing tick упал")
            await asyncio.sleep(self.poll_interval)
