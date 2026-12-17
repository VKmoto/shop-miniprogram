"""Отдельный воркер платформы (этапы 3–4).

Запускается как отдельный процесс/контейнер:
  python -m shop.worker

Всегда обрабатывает provisioning-задачи из control DB (проверка токенов,
создание tenant DB, миграции). При включённом MULTITENANT_RUNTIME_ENABLED
дополнительно запускает tenant-outbox worker и scheduler.
"""
from __future__ import annotations

import asyncio
import logging

from shop import config
from shop.control.backups import BackupScheduler
from shop.control.outbox import ControlOutboxWorker
from shop.control.provisioning import ProvisioningWorker
from shop.db.session import Database

logger = logging.getLogger("shop.worker")


async def run_worker() -> None:
    provisioning = ProvisioningWorker()
    tasks = [
        asyncio.create_task(provisioning.run_forever(), name="provisioning"),
        asyncio.create_task(ControlOutboxWorker().run_forever(), name="control-outbox"),
        asyncio.create_task(BackupScheduler().run_forever(), name="backups"),
    ]
    runtime = None
    legacy = None

    if config.MULTITENANT_RUNTIME_ENABLED:
        from shop.control.billing_worker import BillingWorker
        from shop.control.runtime import TenantRuntime
        from shop.control.watchdog import TenantWatchdogScheduler
        from shop.outbox.scheduler import TenantScheduler
        from shop.outbox.worker import TenantOutboxWorker

        legacy = Database()
        runtime = TenantRuntime(legacy)
        tasks += [
            asyncio.create_task(TenantOutboxWorker(runtime).run_forever(), name="tenant-outbox"),
            asyncio.create_task(TenantScheduler(runtime).run_forever(), name="tenant-scheduler"),
            asyncio.create_task(BillingWorker(runtime).run_forever(), name="billing"),
            asyncio.create_task(TenantWatchdogScheduler().run_forever(), name="tenant-watchdog"),
        ]
    else:
        logger.info("tenant outbox/scheduler не запущены: MULTITENANT_RUNTIME_ENABLED выключен")

    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if runtime is not None:
            await runtime.close()
        if legacy is not None:
            await legacy.dispose()


def main() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
