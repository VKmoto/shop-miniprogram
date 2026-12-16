"""Воркер tenant-outbox: захват задач, повторы, dead-letter, обработка событий."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

from shop.db.models import OutboxEvent, WebhookInbox
from shop.jobs.cleanup import run_cleanup
from shop.jobs.reminder import run_reminders
from shop.outbox import repo as outbox_repo
from shop.tenant_runtime import TenantContext, tenant_scope

logger = logging.getLogger("shop.worker")

Handler = Callable[[TenantContext, dict[str, Any], OutboxEvent], Awaitable[Any]]


class TenantOutboxWorker:
    """Обработчик outbox-событий всех активных магазинов."""

    def __init__(
        self,
        runtime: Any,
        *,
        batch_size: int = 10,
        lease_seconds: int = 60,
        poll_interval: float = 1.0,
        handlers: Optional[dict[str, Handler]] = None,
    ) -> None:
        self.runtime = runtime
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.handlers: dict[str, Handler] = {
            "webhook.update": self._handle_webhook_update,
            "tenant.reminders": self._handle_reminders,
            "tenant.cleanup": self._handle_cleanup,
        }
        if handlers:
            self.handlers.update(handlers)

    # ------------------------------------------------------------------ loop
    async def tick(self) -> dict[str, int]:
        contexts = await self.runtime.active_contexts()
        processed = failed = 0
        for ctx in contexts:
            try:
                result = await self._process_tenant(ctx)
                processed += result["processed"]
                failed += result["failed"]
            except Exception:  # noqa: BLE001 — один магазин не должен ронять остальных
                logger.exception("outbox: ошибка обработки магазина %s", ctx.slug)
        return {"processed": processed, "failed": failed, "tenants": len(contexts)}

    async def _process_tenant(self, ctx: TenantContext) -> dict[str, int]:
        async with ctx.database.session() as session:
            events = await outbox_repo.claim_batch(
                session, limit=self.batch_size, lease_seconds=self.lease_seconds
            )
        processed = failed = 0
        for event in events:
            event_id = int(event.id)
            handler = self.handlers.get(event.event_type)
            try:
                if handler is None:
                    raise ValueError(f"нет обработчика события {event.event_type!r}")
                async with tenant_scope(ctx):
                    await handler(ctx, dict(event.payload or {}), event)
                await self._finish_done(ctx, event_id)
                processed += 1
                logger.info("outbox: %s #%s готово", event.event_type, event_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("outbox: %s #%s — ошибка", event.event_type, event_id)
                await self._finish_failed(ctx, event_id, str(exc))
                failed += 1
        return {"processed": processed, "failed": failed}

    async def run_forever(self) -> None:
        while True:
            try:
                result = await self.tick()
                if result["processed"] or result["failed"]:
                    logger.info("outbox tick: %s", result)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("outbox tick упал")
            await asyncio.sleep(self.poll_interval)

    # ------------------------------------------------------------------ handlers
    async def _handle_webhook_update(
        self, ctx: TenantContext, payload: dict[str, Any], event: OutboxEvent
    ) -> None:
        platform = str(payload.get("platform") or "")
        raw = payload.get("update")
        inbox_id = payload.get("inbox_id")
        if platform not in ("telegram", "max") or not isinstance(raw, dict):
            raise ValueError("webhook.update: некорректные данные")
        async with ctx.database.session() as session:
            inbox = await session.get(WebhookInbox, int(inbox_id)) if inbox_id else None
            if inbox is not None and inbox.status == "processed":
                return
        dispatcher = self.runtime.get_dispatcher(ctx)
        if dispatcher is None or not dispatcher.supports(platform):
            raise RuntimeError(f"у магазина {ctx.slug} выключена платформа {platform}")
        ok = await dispatcher.process_now(platform, raw)
        if not ok:
            raise RuntimeError("диспетчер не смог обработать вебхук")

    async def _handle_reminders(
        self, ctx: TenantContext, payload: dict[str, Any], event: OutboxEvent
    ) -> None:
        if not self.runtime.get_dispatcher(ctx):
            raise RuntimeError(f"у магазина {ctx.slug} нет включённых ботов")
        result = await run_reminders(self.runtime.get_dispatcher(ctx), ctx.database)
        logger.info("tenant reminders %s: %s", ctx.slug, result)

    async def _handle_cleanup(
        self, ctx: TenantContext, payload: dict[str, Any], event: OutboxEvent
    ) -> None:
        result = await run_cleanup(ctx.database)
        logger.info("tenant cleanup %s: %s", ctx.slug, result)

    # ------------------------------------------------------------------ finish
    async def _finish_done(self, ctx: TenantContext, event_id: int) -> None:
        async with tenant_scope(ctx), ctx.database.session() as session:
            event = await session.get(OutboxEvent, event_id)
            if event is None:
                return
            await outbox_repo.mark_done(session, event)
            if event.event_type == "webhook.update":
                inbox_id = (event.payload or {}).get("inbox_id")
                if inbox_id:
                    inbox = await session.get(WebhookInbox, int(inbox_id))
                    if inbox is not None:
                        inbox.status = "processed"
                        inbox.processed_at = outbox_repo.utcnow()
                        inbox.last_error = None

    async def _finish_failed(self, ctx: TenantContext, event_id: int, error: str) -> None:
        async with tenant_scope(ctx), ctx.database.session() as session:
            event = await session.get(OutboxEvent, event_id)
            if event is None:
                return
            await outbox_repo.mark_failed(session, event, error)
            if event.event_type == "webhook.update":
                inbox_id = (event.payload or {}).get("inbox_id")
                if inbox_id:
                    inbox = await session.get(WebhookInbox, int(inbox_id))
                    if inbox is not None:
                        inbox.attempts = int(inbox.attempts or 0) + 1
                        inbox.last_error = error[:2000]
                        if event.status == "failed":
                            inbox.status = "failed"
