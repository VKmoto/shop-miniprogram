"""Сборка планировщика фоновых задач (APScheduler AsyncIOScheduler).

Три job'а:
  • reminder — раз в reminder_min минут (напоминания о зависших заказах);
  • cleanup  — раз в cleanup_min минут (автоочистка просроченных финальных);
  • watchdog — раз в watchdog_min минут (проверка/реконнект вебхуков).

Каждый job обёрнут в `_guard`: фоновая ошибка НЕ должна ронять планировщик —
только лог. Планировщик исполняет корутины в ТОМ ЖЕ event loop, где запущен
(главный loop aiohttp-сервера), поэтому job'ам безопасно работать с
`database.session()` (NullPool) и `dispatcher.submit_notify`.

`build_scheduler`/`setup_jobs` НИЧЕГО не запускают (`start()` — в main)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from shop import config
from shop.jobs.cleanup import run_cleanup
from shop.jobs.reminder import run_reminders
from shop.jobs.watchdog import build_default_adapters, check_webhooks

logger = logging.getLogger("shop.jobs.scheduler")


def _guard(fn: Callable[[], Awaitable[Any]], *, name: str) -> Callable[[], Awaitable[None]]:
    """Обернуть coroutine-фабрику: ловить ВСЕ исключения в job'е (лог), не ронять планировщик."""
    async def _runner() -> None:
        try:
            result = await fn()
            logger.info("job «%s» завершён: %s", name, result)
        except Exception:  # noqa: BLE001 — фоновая задача: пишем лог, живём дальше
            logger.exception("job «%s» упал (планировщик остаётся живым)", name)
    return _runner


def build_scheduler(
    dispatcher: Any,
    database: Any,
    *,
    reminder_min: int = 60,
    cleanup_min: int = 720,
    watchdog_min: int = 15,
    tz: Optional[str] = None,
) -> AsyncIOScheduler:
    """Построить AsyncIOScheduler с 3 job'ами, НЕ запуская его."""
    tz_name = tz or config.TIMEZONE
    scheduler = AsyncIOScheduler(timezone=tz_name)

    scheduler.add_job(
        _guard(lambda: run_reminders(dispatcher, database), name="reminder"),
        "interval", minutes=reminder_min, id="reminder",
        coalesce=True, max_instances=1, replace_existing=True,
    )
    scheduler.add_job(
        _guard(lambda: run_cleanup(database), name="cleanup"),
        "interval", minutes=cleanup_min, id="cleanup",
        coalesce=True, max_instances=1, replace_existing=True,
    )
    scheduler.add_job(
        _guard(lambda: check_webhooks(build_default_adapters()), name="watchdog"),
        "interval", minutes=watchdog_min, id="watchdog",
        coalesce=True, max_instances=1, replace_existing=True,
        # первый прогон — сразу при старте, далее по интервалу: после деплоя
        # вебхув выставляется сам, без 15-минутного молчания бота
        next_run_time=datetime.now(timezone.utc),
    )
    return scheduler


def setup_jobs(
    dispatcher: Any,
    database: Any,
    *,
    reminder_min: int = 60,
    cleanup_min: int = 720,
    watchdog_min: int = 15,
    tz: Optional[str] = None,
) -> AsyncIOScheduler:
    """Собрать и настроить планировщик; ВЕРНУТЬ его не запущенным (start — в main)."""
    scheduler = build_scheduler(
        dispatcher, database,
        reminder_min=reminder_min, cleanup_min=cleanup_min,
        watchdog_min=watchdog_min, tz=tz,
    )
    logger.info("фоновые job'ы настроены: %d шт. (запуск — в main)", len(scheduler.get_jobs()))
    return scheduler
