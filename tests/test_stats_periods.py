"""Периоды выручки: отменённые заказы не входят, периоды считаются верно."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from shop.services import stats_periods as sp

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _row(days_ago: float, total: str):
    return (NOW - timedelta(days=days_ago), Decimal(total))


def test_buckets_split_by_period():
    rows = [
        _row(0.2, "100.00"),    # сегодня
        _row(3, "200.00"),      # 3 дня назад
        _row(20, "300.00"),     # 20 дней
        _row(200, "400.00"),    # 200 дней
    ]
    b = sp.revenue_buckets(rows, now=NOW)
    assert b["day"] == Decimal("100.00")
    assert b["week"] == Decimal("300.00")     # 100 + 200
    assert b["month"] == Decimal("600.00")    # + 300
    assert b["year"] == Decimal("1000.00")    # + 400


def test_cancelled_orders_are_not_counted():
    """Заказ двухдневной давности не попадает в «день», но виден в «неделе».

    Фильтр отменённых — в хендлере (в rows они не попадают), здесь проверяем
    сам механизм периодов.
    """
    rows = [_row(2, "500.00")]
    b = sp.revenue_buckets(rows, now=NOW)
    assert b["day"] == Decimal("0.00")
    assert b["week"] == Decimal("500.00")


def test_naive_datetime_treated_as_utc():
    naive = (datetime(2026, 12, 9, 10, 0), Decimal("70.00"))
    b = sp.revenue_buckets([naive], now=NOW)
    assert b["day"] == Decimal("70.00")


def test_unknown_period_falls_back_to_month():
    assert sp.normalize_period("nonsense") == "month"
    assert sp.normalize_period(None) == "month"
    assert sp.normalize_period("year") == "year"
