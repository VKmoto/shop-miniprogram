"""Напоминания владелице: «заказ не собирается N дней».

Логика (SPEC §3, domain.orders.REMINDER_STATUSES): заказы в статусе APPROVED,
у которых `last_activity_at` старше N_DAYS_REMINDER дней, «зависли» — владелице
шлём напоминание с кнопками «Удалить» / «Написать покупателю» (и ссылкой на
профиль покупателя, если у него есть username).

Разделение для тестов (как в bot.notify):
- `build_reminder_text` / `build_reminder_buttons` — ЧИСТЫЕ функции (без сети,
  без БД): принимают готовый snapshot → строку/кнопки. Проверяются unit-тестами.
- `run_reminders` — оркестратор: читает заказы из БД, для каждого собирает
  snapshot и ставит отправку в queue воркера через `dispatcher.submit_notify`.

ВНИМАНИЕ: кнопки-действия `job_del` / `job_msg` в бот-слой регистрирует ВЛАДЕЛЕЦ
ПОЗЖЕ (см. отчёт) — этот слой только формирует payload, не обрабатывает нажатия.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shop import config
from shop.bot.notify import owner_chat_id
from shop.db.models import Order, PlatformAccount
from shop.domain.orders import REMINDER_STATUSES, STATUS_LABELS, OrderStatus
from shop.messengers.base import ButtonSpec

logger = logging.getLogger("shop.jobs.reminder")

# Короткие ключи payload'а — TG callback_data обязан уложиться в 64 байта
# (проверку держит ButtonSpec.callback_data()).
ACTION_DEL = "job_del"   # «Удалить» зависший заказ
ACTION_MSG = "job_msg"   # «Написать покупателю»


# ------------------------------------------------------------------ чистые хелперы
def _bare(number: str) -> str:
    """Номер без ведущего '#' — компактнее в payload (как в bot.notify)."""
    return number[1:] if number.startswith("#") else number


def _days_since(value: Optional[datetime], now: datetime) -> int:
    """Целое число дней с момента `value` (наивное время считаем UTC, как в БД)."""
    if value is None:
        return 0
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt_timezone.utc)
    delta = now - value
    return max(delta.days, 0)


def _decline_days(days: int) -> str:
    """Склонение «день/дня/дней» для X."""
    mod10, mod100 = days % 10, days % 100
    if mod10 == 1 and mod100 != 11:
        return "день"
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return "дня"
    return "дней"


def _profile_link(platform: str, username: str) -> str:
    """Deep link на профиль покупателя в нужном мессенджере (без сети, чистая)."""
    if not username:
        return ""
    u = username.lstrip("@")
    if platform == "max":
        return f"https://max.ru/{u}"
    return f"https://t.me/{u}"


def _status_label(status: str) -> str:
    try:
        return STATUS_LABELS[OrderStatus(status)]
    except (ValueError, KeyError):
        return status or ""


# ------------------------------------------------------------------ builder текста
def build_reminder_text(snapshot: dict, days: int) -> str:
    """Русский текст напоминания владелице из ГОТОВОГО snapshot'а (чисто, без сети).

    snapshot ждёт простые поля: number, customer_name, customer_phone, total,
    status, platform. Дней показывает столько, сколько реально прошло с
    `last_activity_at`.
    """
    snap = snapshot or {}
    number = snap.get("number", "") or ""
    name = snap.get("customer_name", "") or ""
    phone = snap.get("customer_phone", "") or ""
    total = snap.get("total", "") or ""
    label = snap.get("status_label") or _status_label(snap.get("status", ""))

    lines: list[str] = ["⏳ Заказ не собирается"]

    head = number
    if label:
        head = f"{number} · {label}" if number else label
    if head:
        lines.append(head)

    if days > 0:
        lines.append(f"⌛ С последнего действия: {days} {_decline_days(days)}")

    buyer = " · ".join(x for x in (name, phone) if x)
    if buyer:
        lines.append(f"👤 {buyer}")

    if total:
        lines.append(f"💰 Итого: {total}")

    return "\n".join(lines)


# ------------------------------------------------------------------ builder кнопок
def build_reminder_buttons(
    order_number: str, *, username: str = "", platform: str = "telegram"
) -> list[list[ButtonSpec]]:
    """Кнопки напоминания. Ряд действий (callback) + опц. ряд со ссылкой на профиль.

    payload: {"a":"job_del","n":"<номер без #>"} и {"a":"job_msg","n":...} —
    ключи короткие, чтобы TG callback_data уложился в 64 байта (см. ButtonSpec).
    Ссылка на покупателя — отдельным рядом: интерактивных (link) кнопок в ряду
    у MAX не больше 3, поэтому не смешиваем с callback.
    """
    n = _bare(order_number or "")
    rows: list[list[ButtonSpec]] = [[
        ButtonSpec(kind="callback", text="🗑 Удалить", payload={"a": ACTION_DEL, "n": n}),
        ButtonSpec(kind="callback", text="✉️ Написать покупателю",
                   payload={"a": ACTION_MSG, "n": n}),
    ]]
    link = _profile_link(platform, username)
    if link:
        rows.append([ButtonSpec(kind="link", text="👤 Профиль покупателя", url=link)])
    return rows


# ------------------------------------------------------------------ snapshot из строки
def _snapshot_from_row(order: Any, username: Optional[str]) -> dict:
    """ORM Order (+ username из join) → простые поля для builder'ов.

    Вызывать ВНУТРИ активной сессии: relationship за её пределы не выносим
    (здесь relationship'ы и не нужны — берём только скалярные колонки).
    """
    platform = getattr(order, "platform", "") or "telegram"
    status = getattr(order, "status", "") or ""
    return {
        "number": getattr(order, "number", "") or "",
        "status": status,
        "status_label": _status_label(status),
        "customer_name": getattr(order, "customer_name", "") or "",
        "customer_phone": getattr(order, "customer_phone", "") or "",
        "total": str(getattr(order, "total", "") or ""),
        "platform": platform,
        "username": username or "",
    }


def _notify(dispatcher: Any, snapshot: dict, days: int) -> bool:
    """Собрать text+buttons и поставить отправку в loop воркера платформы."""
    raw_platform = snapshot.get("platform") or ""
    # Уведомление уходит владелице; «ручной» заказ (platform=manual/None) шлём в TG.
    notify_platform = raw_platform if raw_platform in ("telegram", "max") else "telegram"

    text = build_reminder_text(snapshot, days)
    buttons = build_reminder_buttons(
        snapshot.get("number", ""),
        username=snapshot.get("username", ""),
        platform=raw_platform or "telegram",
    )
    chat_id = owner_chat_id(notify_platform)

    submit = getattr(dispatcher, "submit_notify", None)
    if not callable(submit):
        logger.warning("у dispatcher нет submit_notify — напоминание не отправлено")
        return False

    def _fn(api):
        # fn вернёт корутину; воркер выполнит её через run_until_complete в своём loop.
        return api.send_text(chat_id, text, buttons)

    return bool(submit(notify_platform, _fn))


# ------------------------------------------------------------------ запрос «зависших»
async def fetch_stale_orders(session: AsyncSession, *, n_days: int,
                             now: Optional[datetime] = None) -> list[Order]:
    """Заказы REMINDER_STATUSES с last_activity_at старше now−n_days.

    Простой `select(Order, username)` с outerjoin на аккаунт (нужен username для
    deep link) и where по статусу + дедлайну. Сортировка — самые старые вперёд.
    """
    cutoff = (now or datetime.now(dt_timezone.utc)) - timedelta(days=n_days)
    stmt = (
        select(Order, PlatformAccount.username)
        .outerjoin(PlatformAccount, Order.account_id == PlatformAccount.id)
        .where(Order.status.in_([s.value for s in REMINDER_STATUSES]))
        .where(Order.last_activity_at < cutoff)
        .order_by(Order.last_activity_at.asc())
    )
    rows = (await session.execute(stmt)).all()
    return list(rows)


# ------------------------------------------------------------------ оркестратор
async def run_reminders(dispatcher: Any, database: Any, *,
                        n_days: Optional[int] = None) -> int:
    """Разослать владелице напоминания о зависших заказах. Возвращает число отправленных.

    Отправка — ТОЛЬКО через `dispatcher.submit_notify` (loop воркера): фоновый job
    живёт в event loop планировщика, а адаптер мессенджера — в loop воркера,
    поэтому прямой send_text из этого loop недопустим.
    """
    days = int(n_days if n_days is not None else config.N_DAYS_REMINDER)
    now = datetime.now(dt_timezone.utc)
    sent = 0
    async with database.session() as session:
        rows = await fetch_stale_orders(session, n_days=days, now=now)
        for row in rows:
            order, username = row[0], row[1]
            snapshot = _snapshot_from_row(order, username)
            since_days = _days_since(getattr(order, "last_activity_at", None), now)
            if _notify(dispatcher, snapshot, since_days):
                sent += 1
    if sent:
        logger.info("напоминаний отправлено: %d (порог %d дн.)", sent, days)
    return sent
