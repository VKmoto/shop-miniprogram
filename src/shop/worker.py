"""Отдельный воркер мультитенантной платформы (этап 3).

Запускается как отдельный процесс/контейнер:
  python -m shop.worker

Пока MULTITENANT_RUNTIME_ENABLED выключен, воркер ничего не делает и выходит.
При включённом рантайме он:
  - забирает задачи из outbox каждого активного магазина;
  - ставит периодические задачи (только лидер через PostgreSQL advisory lock);
  - обрабатывает вебхуки ботов через durable inbox → outbox.
"""
from __future__ import annotations

import asyncio
import logging

from shop import config
from shop.control.runtime import TenantRuntime
from shop.db.session import Database
from shop.outbox.scheduler import TenantScheduler
from shop.outbox.worker import TenantOutboxWorker

logger = logging.getLogger("shop.worker")


async def run_worker() -> None:
    if not config.MULTITENANT_RUNTIME_ENABLED:
        logger.info("tenant worker: MULTITENANT_RUNTIME_ENABLED выключен — выходим")
        return

    legacy = Database()
    runtime = TenantRuntime(legacy)
    outbox_worker = TenantOutboxWorker(runtime)
    scheduler = TenantScheduler(runtime)
    tasks = [
        asyncio.create_task(outbox_worker.run_forever(), name="tenant-outbox"),
        asyncio.create_task(scheduler.run_forever(), name="tenant-scheduler"),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await runtime.close()
        await legacy.dispose()


def main() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
