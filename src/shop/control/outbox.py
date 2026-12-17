"""Consumer управляющего outbox: backup.run, alert.email, tenant.watchdog."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import or_, select

from shop.control.db import control_database
from shop.control.host_agent import host_agent_post
from shop.control.models import ControlOutbox

logger = logging.getLogger("shop.control_outbox")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def enqueue_control_event(
    session, event_type: str, payload: dict[str, Any], *,
    tenant_id=None, dedupe_key: Optional[str] = None,
    available_at: Optional[datetime] = None,
) -> ControlOutbox:
    if dedupe_key:
        existing = await session.scalar(
            select(ControlOutbox).where(ControlOutbox.dedupe_key == dedupe_key)
        )
        if existing is not None:
            return existing
    event = ControlOutbox(
        tenant_id=tenant_id, event_type=event_type, payload=payload,
        dedupe_key=dedupe_key, status="pending", available_at=available_at or utcnow(),
    )
    session.add(event)
    await session.flush()
    return event


async def _send_alert(payload: dict) -> None:
    subject = str(payload.get("subject") or "Алерт платформы")
    text = str(payload.get("text") or "")
    if not text:
        raise RuntimeError("пустой текст алерта")
    await host_agent_post("/mail", {"subject": subject, "text": text}, timeout=120.0)


class ControlOutboxWorker:
    def __init__(self, *, poll_interval: float = 5.0, max_attempts: int = 5) -> None:
        self.poll_interval = poll_interval
        self.max_attempts = max_attempts

    async def tick(self) -> bool:
        logger.info("control_outbox: тик consumer'а")
        database = control_database()
        event_id = None
        try:
            async with database.session() as session:
                now = utcnow()
                event = await session.scalar(
                    select(ControlOutbox)
                    .where(
                        ControlOutbox.status == "pending",
                        ControlOutbox.available_at <= now,
                        or_(ControlOutbox.locked_until.is_(None), ControlOutbox.locked_until < now),
                    )
                    .order_by(ControlOutbox.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if event is None:
                    return False
                if (event.attempts or 0) >= self.max_attempts:
                    event.status = "failed"
                    event.last_error = event.last_error or "превышено число попыток"
                    return False
                event.status = "running"
                event.attempts = (event.attempts or 0) + 1
                event.locked_until = now + timedelta(minutes=10)
                event_id = int(event.id)
        finally:
            await database.dispose()

        try:
            async with database.session() as session:
                event = await session.get(ControlOutbox, event_id)
                if event is None:
                    return True
                event_type, payload = event.event_type, dict(event.payload or {})
                logger.info("control_outbox: взято событие #%s (%s)", event_id, event_type)
            if event_type == "backup.run":
                from shop.control.backups import run_backup_event
                await run_backup_event(event_id)
            elif event_type == "alert.email":
                await _send_alert(payload)
            elif event_type == "tenant.watchdog":
                from shop.control.watchdog import run_tenant_watchdog
                await run_tenant_watchdog(event_id)
            else:
                raise RuntimeError(f"неизвестный тип события {event_type}")
            logger.info("control_outbox: событие %s обработано", event_type)
        except Exception as exc:  # noqa: BLE001
            logger.exception("control_outbox event #%s упал", event_id)
            async with database.session() as session:
                event = await session.get(ControlOutbox, event_id)
                if event is not None:
                    event.locked_until = None
                    event.last_error = str(exc)[:2000]
                    if (event.attempts or 0) >= self.max_attempts:
                        event.status = "failed"
                    else:
                        event.status = "pending"
                        event.available_at = utcnow() + timedelta(seconds=30 * max(1, event.attempts or 1))
            return True

        async with database.session() as session:
            event = await session.get(ControlOutbox, event_id)
            if event is not None:
                event.status = "done"
                event.locked_until = None
                event.last_error = None
        return True

    async def run_forever(self) -> None:
        while True:
            try:
                worked = await self.tick()
                if worked:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("control_outbox tick упал")
            await asyncio.sleep(self.poll_interval)
