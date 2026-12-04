"""Фоновые сервисы (Этап 7): напоминания, автоочистка, вебхук-сторож.

Слой НЕ знает о мессенджерах напрямую — владелец уведомляется только через
`dispatcher.submit_notify` (см. api.dispatcher), а БД трогает только через
`database.session()` (NullPool — безопасно из event loop планировщика).

Точка сборки — `setup_jobs(dispatcher, database)` (см. scheduler.py): она
строит настроенный AsyncIOScheduler, но НЕ запускает его (старт в main).
"""
from __future__ import annotations

from shop.jobs.cleanup import FINAL_STATUSES, expired_orders_stmt, run_cleanup
from shop.jobs.reminder import (
    ACTION_DEL,
    ACTION_MSG,
    build_reminder_buttons,
    build_reminder_text,
    run_reminders,
)
from shop.jobs.scheduler import build_scheduler, setup_jobs
from shop.jobs.watchdog import build_default_adapters, check_webhooks, enabled_platforms

__all__ = [
    "run_reminders",
    "build_reminder_text",
    "build_reminder_buttons",
    "ACTION_DEL",
    "ACTION_MSG",
    "run_cleanup",
    "FINAL_STATUSES",
    "expired_orders_stmt",
    "check_webhooks",
    "enabled_platforms",
    "build_default_adapters",
    "build_scheduler",
    "setup_jobs",
]
