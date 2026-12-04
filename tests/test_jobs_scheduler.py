"""Тест сборки планировщика: build_scheduler/setup_jobs → 3 job'а, НЕ запущен.

APScheduler есть в requirements (>=3.11,<4). В APScheduler 3.x `get_jobs()` на
НЕзапущенном планировщике возвращает [] (job'ы лежат в pending-списке), поэтому
чтобы прочитать job'ы — тест кратко стартует планировщик в СВОЁМ async-loop и
сразу глушит. При этом отдельно проверяем, что сам build/setup НЕ запускает
`start()` (до нашего start() `sched.running` обязан быть False)."""
from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from shop.jobs.scheduler import build_scheduler, setup_jobs


def _ids(sched):
    return {j.id for j in sched.get_jobs()}


async def test_build_scheduler_three_jobs_not_started_by_build():
    sched = build_scheduler(object(), object())
    assert isinstance(sched, AsyncIOScheduler)
    assert sched.running is False          # build сам НИКОГДА не стартует
    sched.start()
    try:
        assert _ids(sched) == {"reminder", "cleanup", "watchdog"}
        assert len(sched.get_jobs()) == 3
    finally:
        sched.shutdown(wait=False)


async def test_build_scheduler_custom_intervals():
    sched = build_scheduler(object(), object(), reminder_min=5,
                            cleanup_min=60, watchdog_min=1)
    sched.start()
    try:
        minutes = {j.id: j.trigger.interval.total_seconds() / 60.0
                   for j in sched.get_jobs()}
        assert minutes == {"reminder": 5.0, "cleanup": 60.0, "watchdog": 1.0}
    finally:
        sched.shutdown(wait=False)


async def test_setup_jobs_returns_configured_scheduler():
    sched = setup_jobs(object(), object())
    assert sched.running is False          # setup НИКОГДА не стартует
    sched.start()
    try:
        assert _ids(sched) == {"reminder", "cleanup", "watchdog"}
    finally:
        sched.shutdown(wait=False)
