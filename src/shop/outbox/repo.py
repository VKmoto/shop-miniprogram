"""Транзакционный outbox магазина: постановка, захват и завершение задач."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import OutboxEvent


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def enqueue(
    session: AsyncSession,
    event_type: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    dedupe_key: Optional[str] = None,
    available_at: Optional[datetime] = None,
    max_attempts: int = 5,
) -> OutboxEvent:
    event = OutboxEvent(
        event_type=event_type,
        payload=payload or {},
        dedupe_key=dedupe_key,
        available_at=available_at or utcnow(),
        max_attempts=max_attempts,
        status="pending",
    )
    session.add(event)
    await session.flush()
    return event


async def enqueue_unique(
    session: AsyncSession,
    event_type: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    dedupe_key: str,
    available_at: Optional[datetime] = None,
    max_attempts: int = 5,
) -> bool:
    """Вставить событие, если dedupe_key ещё не занят. True — вставлено."""
    stmt = (
        pg_insert(OutboxEvent)
        .values(
            event_type=event_type,
            payload=payload or {},
            dedupe_key=dedupe_key,
            available_at=available_at or utcnow(),
            max_attempts=max_attempts,
            status="pending",
            attempts=0,
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )
    result = await session.execute(stmt)
    return bool(result.rowcount)


async def claim_batch(
    session: AsyncSession,
    *,
    limit: int = 10,
    lease_seconds: int = 60,
) -> list[OutboxEvent]:
    """Захватить пачку готовых задач через FOR UPDATE SKIP LOCKED."""
    now = utcnow()
    stmt = (
        select(OutboxEvent)
        .where(
            OutboxEvent.status.in_(("pending", "processing")),
            OutboxEvent.available_at <= now,
            or_(
                OutboxEvent.locked_until.is_(None),
                OutboxEvent.locked_until < now,
            ),
        )
        .order_by(OutboxEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    events = list((await session.scalars(stmt)).all())
    for event in events:
        if event.attempts >= event.max_attempts:
            event.status = "failed"
            event.locked_until = None
            event.last_error = event.last_error or "превышено число попыток"
            continue
        event.status = "processing"
        event.attempts += 1
        event.locked_until = now + timedelta(seconds=lease_seconds)
    await session.flush()
    return [e for e in events if e.status == "processing"]


def _backoff(event: OutboxEvent) -> datetime:
    delay = min(300, 5 * (2 ** max(0, int(event.attempts or 1) - 1)))
    return utcnow() + timedelta(seconds=delay)


async def mark_done(session: AsyncSession, event: OutboxEvent) -> None:
    event.status = "done"
    event.locked_until = None
    event.last_error = None
    await session.flush()


async def mark_failed(session: AsyncSession, event: OutboxEvent, error: str) -> None:
    event.last_error = (error or "ошибка")[:2000]
    event.locked_until = None
    if (event.attempts or 0) >= (event.max_attempts or 5):
        event.status = "failed"
    else:
        event.status = "pending"
        event.available_at = _backoff(event)
    await session.flush()
