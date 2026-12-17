"""Ежедневные бэкапы control DB и tenant DB, лимит/алерты, статусы."""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.engine import make_url

from shop.control.db import control_database
from shop.control.host_agent import host_agent_post
from shop.control.models import BackupRun, ControlOutbox, Tenant

logger = logging.getLogger("shop.backups")
BACKUP_LIMIT_BYTES = int(os.getenv("BACKUP_LIMIT_BYTES") or str(5 * 1024 ** 3))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BackupError(RuntimeError):
    pass


def _control_database_name() -> str:
    raw = (os.getenv("CONTROL_DATABASE_URL") or "").strip()
    if not raw:
        raise BackupError("CONTROL_DATABASE_URL не задан")
    name = make_url(raw).database
    if not name:
        raise BackupError("CONTROL_DATABASE_URL не содержит имя базы")
    return name


async def _enqueue_alert(session, *, subject: str, text: str, dedupe_key: str, tenant_id=None) -> None:
    from shop.control.outbox import enqueue_control_event

    await enqueue_control_event(
        session, "alert.email", {"subject": subject, "text": text},
        tenant_id=tenant_id, dedupe_key=dedupe_key,
    )


class BackupScheduler:
    """Раз в сутки (и по требованию — dedupe-ключ `backup:once:<key>`) ставит
    в control_outbox backup.run для control DB и каждого магазина."""

    def __init__(self, *, poll_interval: float = 3600.0) -> None:
        self.poll_interval = poll_interval

    async def enqueue_once(self, session, key: str, *, scope: str, database: str,
                           tenant_id=None) -> None:
        """Одиноразовый бэкап с уникальным ключом (для пост-миграционных бэкапов)."""
        from shop.control.outbox import enqueue_control_event

        await enqueue_control_event(
            session, "backup.run",
            {"database": database, "scope": scope, "tenant_id": str(tenant_id) if tenant_id else None},
            tenant_id=tenant_id, dedupe_key=f"backup:once:{key}",
        )

    async def tick(self, now: Optional[datetime] = None) -> int:
        now = now or utcnow()
        day = now.strftime("%Y-%m-%d")
        database = control_database()
        count = 0
        try:
            async with database.session() as session:
                from shop.control.outbox import enqueue_control_event

                control_db = _control_database_name()
                await enqueue_control_event(
                    session, "backup.run", {"database": control_db, "scope": "control"},
                    dedupe_key=f"backup:{day}:control:{control_db}",
                )
                count += 1
                tenants = list((await session.scalars(
                    select(Tenant).where(
                        Tenant.status.in_(("active", "suspended")),
                        Tenant.db_name.is_not(None),
                    )
                )).all())
                for tenant in tenants:
                    await enqueue_control_event(
                        session, "backup.run",
                        {"database": tenant.db_name, "scope": "tenant",
                         "tenant_id": str(tenant.id), "tenant_slug": tenant.slug},
                        tenant_id=tenant.id,
                        dedupe_key=f"backup:{day}:tenant:{tenant.db_name}",
                    )
                    count += 1
        finally:
            await database.dispose()
        return count

    async def run_forever(self) -> None:
        while True:
            try:
                n = await self.tick()
                logger.info("backup scheduler: поставлено задач %s", n)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("backup scheduler tick упал")
            await asyncio.sleep(self.poll_interval)


async def run_backup_event(event_id: int) -> None:
    """Обработчик события control_outbox backup.run."""
    database = control_database()
    try:
        async with database.session() as session:
            event = await session.get(ControlOutbox, event_id)
            if event is None:
                raise BackupError("событие backup.run не найдено")
            payload = dict(event.payload or {})
            db = str(payload.get("database") or "")
            scope = str(payload.get("scope") or "tenant")
            tenant_id = event.tenant_id
            if not db:
                raise BackupError("в событии backup.run нет database")
            run = BackupRun(
                tenant_id=tenant_id, scope=scope, database_name=db,
                status="running", started_at=utcnow(),
            )
            session.add(run)
            await session.flush()
            run_id = run.id
        try:
            result = await host_agent_post("/backup", {"database": db}, timeout=1800.0)
            if not result.get("ok"):
                raise BackupError(str(result.get("error") or "host-agent backup failed"))
        except Exception as exc:  # noqa: BLE001
            message = str(exc)[:2000]
            async with database.session() as session:
                run = await session.get(BackupRun, run_id)
                if run is not None:
                    run.status = "failed"
                    run.finished_at = utcnow()
                    run.error = message
                await _enqueue_alert(
                    session,
                    subject=f"Сбой бэкапа: {db}",
                    text=f"Не удался ежедневный бэкап базы {db}.\nОшибка: {message}",
                    dedupe_key=f"backup-fail:{event_id}",
                    tenant_id=tenant_id,
                )
            raise BackupError(message) from exc

        usage = int(result.get("usage_bytes") or 0)
        async with database.session() as session:
            run = await session.get(BackupRun, run_id)
            if run is not None:
                run.status = "success"
                run.finished_at = utcnow()
                run.size_bytes = int(result.get("size_bytes") or 0)
                run.path = str(result.get("path") or "")
                run.error = None
            if usage >= int(BACKUP_LIMIT_BYTES * 0.8):
                pct = int(usage * 100 / BACKUP_LIMIT_BYTES)
                day = utcnow().strftime("%Y-%m-%d")
                await _enqueue_alert(
                    session,
                    subject=f"Бэкапы используют {pct}% лимита",
                    text=(
                        f"Объём бэкапов в /home/deploy/backups/shop достиг {pct}% "
                        f"лимита 5 ГБ. При 100% старые дневные наборы будут удалены "
                        f"(последний успешный бэкап каждого магазина сохраняется)."
                    ),
                    dedupe_key=f"backup-usage80:{day}",
                )
    finally:
        await database.dispose()
