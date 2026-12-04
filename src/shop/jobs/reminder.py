"""Напоминания владелице: «вы не ответили в чате заказа N часов».

Логика (решение владелицы): заказ создаётся сразу с чатом и ждёт ответа.
Таймер напоминания ведём НЕ по «зависанию статуса», а по ЧАТУ:

  • якорь = время последнего ВХОДЯЩЕГО сообщения покупателя (author=buyer);
    если покупатель ещё не писал — время создания заказа;
  • напоминание нужно, пока владелица не ответила ПОЗЖЕ этого якоря
    (последнее сообщение author=owner не новее якоря, либо его вовсе нет);
  • срабатывает, когда якорь старше now − REMINDER_HOURS (настройка в часах).

Заказы только в REMINDER_STATUSES = {NEW, APPROVED}: исполненные (COMPLETED) и
отменённые (CANCELLED), а также взятые в сборку/доставку (ASSEMBLING, SHIPPED)
напоминаний НЕ получают.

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

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from shop import config
from shop.bot.notify import owner_chat_id
from shop.db.models import Order, OrderMessage, PlatformAccount, Setting
from shop.domain.orders import REMINDER_STATUSES
from shop.kit.i18n import days_unit, hours_unit, status_label, t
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


def _since(value: Optional[datetime], now: datetime, unit: str) -> int:
    """Целое число `unit` (hours|days) с момента `value` (наивное время — как UTC)."""
    if value is None:
        return 0
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt_timezone.utc)
    delta = now - value
    if unit == "days":
        return max(delta.days, 0)
    return max(int(delta.total_seconds() // 3600), 0)


def _decline(n: int, unit: str) -> str:
    """Склонение счётной единицы через i18n-словарь (unit.hour.* / unit.day.*)."""
    return days_unit(n) if unit == "days" else hours_unit(n)


def _since_to_hours(n: int, unit: str) -> int:
    """Перевести порог (n в unit) в часы — для SQL-дедлайна (хранится в часах)."""
    return n * 24 if unit == "days" else n


def _profile_link(platform: str, username: str) -> str:
    """Deep link на профиль покупателя в нужном мессенджере (без сети, чистая)."""
    if not username:
        return ""
    u = username.lstrip("@")
    if platform == "max":
        return f"https://max.ru/{u}"
    return f"https://t.me/{u}"


def _status_label(status: str) -> str:
    return status_label(status)


# ------------------------------------------------------------------ builder текста
def build_reminder_text(snapshot: dict, n: int, unit: str = "hours") -> str:
    """Русский текст напоминания владелице из ГОТОВОГО snapshot'а (чисто, без сети).

    snapshot ждёт простые поля: number, customer_name, customer_phone, total,
    status, platform. `n`+`unit` (hours|days) — сколько реально прошло с якоря
    чата (последнее сообщение покупателя / создание заказа). Единицу выбирает
    владелица в настройках — reminder может быть и в часах, и в днях.
    """
    snap = snapshot or {}
    number = snap.get("number", "") or ""
    name = snap.get("customer_name", "") or ""
    phone = snap.get("customer_phone", "") or ""
    total = snap.get("total", "") or ""
    label = snap.get("status_label") or _status_label(snap.get("status", ""))

    lines: list[str] = [t("reminder.title")]

    head = number
    if label:
        head = f"{number} · {label}" if number else label
    if head:
        lines.append(head)

    if n > 0:
        if unit == "days":
            lines.append(t("reminder.since", days=n, unit=_decline(n, "days")))
        else:
            lines.append(t("reminder.since_hours", hours=n, unit=_decline(n, "hours")))

    buyer = " · ".join(x for x in (name, phone) if x)
    if buyer:
        lines.append(t("notify.buyer_line", value=buyer))

    if total:
        lines.append(t("notify.total", total=total))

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
        ButtonSpec(kind="callback", text=t("reminder.delete_button"), payload={"a": ACTION_DEL, "n": n}),
        ButtonSpec(kind="callback", text=t("reminder.message_button"),
                   payload={"a": ACTION_MSG, "n": n}),
    ]]
    link = _profile_link(platform, username)
    if link:
        rows.append([ButtonSpec(kind="link", text=t("reminder.profile_button"), url=link)])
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


def _notify(dispatcher: Any, snapshot: dict, n: int, unit: str) -> bool:
    """Собрать text+buttons и поставить отправку в loop воркера платформы."""
    raw_platform = snapshot.get("platform") or ""
    # Уведомление уходит владелице; «ручной» заказ (platform=manual/None) шлём в TG.
    notify_platform = raw_platform if raw_platform in ("telegram", "max") else "telegram"

    text = build_reminder_text(snapshot, n, unit)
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


# ------------------------------------------------------------------ настройки интервала
# Единицу напоминания выбирает владелица: 'hours' или 'days'. Значение + единица
# хранятся в Setting "settings" (reminder_value, reminder_unit); дефолт — из config.
REMINDER_UNITS = ("hours", "days")


async def get_reminder_interval(session: AsyncSession) -> tuple[int, str]:
    """Порог напоминания (значение, единица) из настроек владелицы.

    Единицу НЕ выбираем за неё: 'hours' или 'days' как она указала. Если настройка
    не задана — дефолт REMINDER_HOURS в часах (или N_DAYS_REMINDER, если unit=days).
    """
    unit = "hours"
    n: Optional[int] = None
    setting = await session.get(Setting, "settings")
    val = (setting.value if setting else {}) or {}
    raw_unit = str(val.get("reminder_unit") or "").strip().lower()
    if raw_unit in REMINDER_UNITS:
        unit = raw_unit
    raw_n = val.get("reminder_value")
    if isinstance(raw_n, (int, float)) and raw_n >= 1:
        n = int(raw_n)
    if n is None:
        n = config.N_DAYS_REMINDER if unit == "days" else config.REMINDER_HOURS
    return max(n, 1), unit


# ------------------------------------------------------------------ запрос «ожидающих ответа»
async def fetch_stale_orders(session: AsyncSession, *,
                             hours_threshold: int,
                             now: Optional[datetime] = None) -> list[tuple]:
    """Заказы REMINDER_STATUSES, где владелица не ответила в чате `hours_threshold` ч.

    Чат-якорь = время последнего ВХОДЯЩЕГО сообщения покупателя (author=buyer);
    если покупатель не писал — время создания заказа (created_at). Напоминание
    нужно, пока последний ответ владелицы (author=owner, не системное) отсутствует
    либо СТАРШЕ якоря. Сортировка — самые старые вперёд.

    Реализация — один запрос с коррелированными подзапросами (совместимо с фейком
    в unit-тестах: там важен compile(), а не реальные строки).
    """
    now = now or datetime.now(dt_timezone.utc)
    cutoff = now - timedelta(hours=hours_threshold)

    last_buyer = (
        select(func.max(OrderMessage.created_at))
        .where(OrderMessage.order_id == Order.id, OrderMessage.author == "buyer")
        .correlate(Order).scalar_subquery()
    )
    last_owner = (
        select(func.max(OrderMessage.created_at))
        .where(OrderMessage.order_id == Order.id,
               OrderMessage.author == "owner",
               OrderMessage.is_system.is_(False))
        .correlate(Order).scalar_subquery()
    )
    anchor = func.coalesce(last_buyer, Order.created_at).label("anchor")

    stmt = (
        select(Order, PlatformAccount.username, anchor)
        .outerjoin(PlatformAccount, Order.account_id == PlatformAccount.id)
        .where(Order.status.in_([s.value for s in REMINDER_STATUSES]))
        .where(anchor < cutoff)
        .where(or_(last_owner.is_(None), last_owner < anchor))
        .order_by(anchor.asc())
    )
    rows = (await session.execute(stmt)).all()
    return list(rows)


# ------------------------------------------------------------------ оркестратор
async def run_reminders(dispatcher: Any, database: Any, *,
                        value: Optional[int] = None,
                        unit: Optional[str] = None) -> int:
    """Разослать владелице напоминания «не ответили в чате». Число отправленных.

    Интервал (значение + единица) берётся из настроек (см. get_reminder_interval);
    параметры value/unit — явное переопределение (для тестов/админки).

    Отправка — ТОЛЬКО через `dispatcher.submit_notify` (loop воркера): фоновый job
    живёт в event loop планировщика, а адаптер мессенджера — в loop воркера,
    поэтому прямой send_text из этого loop недопустим.
    """
    now = datetime.now(dt_timezone.utc)
    sent = 0
    async with database.session() as session:
        # Значение и единицу берём из настроек, только если вызывающий не задал оба.
        if value is not None and unit is not None:
            n, u = int(value), (unit if unit in REMINDER_UNITS else "hours")
        else:
            n, u = await get_reminder_interval(session)
            if value is not None:
                n = int(value)
            if unit is not None and unit in REMINDER_UNITS:
                u = unit
        rows = await fetch_stale_orders(session, hours_threshold=_since_to_hours(n, u), now=now)
        for row in rows:
            order, username = row[0], row[1]
            snapshot = _snapshot_from_row(order, username)
            since = _since(getattr(order, "created_at", None), now, u)
            if _notify(dispatcher, snapshot, since, u):
                sent += 1
    if sent:
        logger.info("напоминаний отправлено: %d (порог %d %s)", sent, n, u)
    return sent
