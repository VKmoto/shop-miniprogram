"""Планировщик tenant-платформы: только лидер ставит периодические задачи.

Периодические события ставятся в outbox каждого активного магазина с dedupe
ключом на период. Поэтому рестарт лидера не создаёт дублей, а сами задачи
исполняются outbox-воркером.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text

from shop.outbox.repo import enqueue_unique, utcnow

logger = logging.getLogger("shop.scheduler")

# 64-битный ключ advisory-lock'а лидера scheduler'а.
LEADER_LOCK_KEY = 0x73686F705F736368


class TenantScheduler:
    def __init__(
        self,
        runtime: Any,
        *,
        interval_s: float = 60.0,
        retry_interval_s: float = 30.0,
        reminders_period_s: int = 3600,
        cleanup_period_s: int = 12 * 3600,
    ) -> None:
        self.runtime = runtime
        self.interval_s = interval_s
        self.retry_interval_s = retry_interval_s
        self.reminders_period_s = reminders_period_s
        self.cleanup_period_s = cleanup_period_s

    async def tick(self, now: Optional[datetime] = None) -> dict[str, int]:
        current = now or utcnow()
        contexts = await self.runtime.active_contexts()
        enqueued = 0
        for ctx in contexts:
            try:
                async with ctx.database.session() as session:
                    reminder_bucket = int(current.timestamp() // self.reminders_period_s)
                    cleanup_bucket = int(current.timestamp() // self.cleanup_period_s)
                    if await enqueue_unique(
                        session,
                        "tenant.reminders",
                        {"slug": ctx.slug},
                        dedupe_key=f"schedule:reminders:{ctx.slug}:{reminder_bucket}",
                    ):
                        enqueued += 1
                    if await enqueue_unique(
                        session,
                        "tenant.cleanup",
                        {"slug": ctx.slug},
                        dedupe_key=f"schedule:cleanup:{ctx.slug}:{cleanup_bucket}",
                    ):
                        enqueued += 1
            except Exception:  # noqa: BLE001 — один магазин не валит планировщик
                logger.exception("scheduler: ошибка постановки задач для %s", ctx.slug)
        return {"tenants": len(contexts), "enqueued": enqueued}

    async def run_forever(self) -> None:
        while True:
            try:
                async with self.runtime.control_db._engine.connect() as conn:
                    got = await conn.scalar(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": LEADER_LOCK_KEY}
                    )
                    await conn.commit()
                    if not got:
                        logger.info("scheduler: лидер уже запущен, ждём")
                    else:
                        logger.info("scheduler: стали лидером")
                        try:
                            while True:
                                try:
                                    result = await self.tick()
                                    logger.info("scheduler tick: %s", result)
                                except asyncio.CancelledError:
                                    raise
                                except Exception:  # noqa: BLE001
                                    logger.exception("scheduler tick упал")
                                await asyncio.sleep(self.interval_s)
                        finally:
                            try:
                                await conn.execute(
                                    text("SELECT pg_advisory_unlock(:key)"),
                                    {"key": LEADER_LOCK_KEY},
                                )
                                await conn.commit()
                            except Exception:  # noqa: BLE001
                                logger.exception("scheduler: не удалось освободить lock")
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — control DB/соединение; повторим
                logger.exception("scheduler: не удалось взять лидер-лок")
            await asyncio.sleep(self.retry_interval_s)
