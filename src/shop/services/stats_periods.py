"""Периоды выручки для «Обзора»: день / неделя / месяц / год.

Считаем все четыре периода одним проходом по строкам заказов, чтобы свайп по
карточке выручки показывал готовые цифры сразу, без запроса на каждый свайп.

Отменённые заказы в выручку НЕ входят: иначе получается завышение (владелица
заметила это первой).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Optional

PERIOD_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
DEFAULT_PERIOD = "month"


def normalize_period(value: Optional[str]) -> str:
    return value if value in PERIOD_DAYS else DEFAULT_PERIOD


def _as_utc(value: datetime) -> datetime:
    """Postgres может отдать время без tz — считаем его UTC (так и пишем)."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def revenue_buckets(
    rows: Iterable[tuple[datetime, Decimal]],
    now: Optional[datetime] = None,
) -> dict[str, Decimal]:
    """Суммы выручки по периодам. rows — (created_at, total) без отменённых."""
    moment = now or datetime.now(timezone.utc)
    buckets = {key: Decimal("0.00") for key in PERIOD_DAYS}
    for created_at, total in rows:
        created = _as_utc(created_at)
        amount = Decimal(str(total or 0))
        for key, days in PERIOD_DAYS.items():
            if created >= moment - timedelta(days=days):
                buckets[key] += amount
    return buckets
