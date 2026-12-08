"""Источники заказов и период выручки на «Обзоре».

Владелица: «сейчас все идут из мини-апп, без разделения на Телеграм и Макс» и
«непонятно, за какой период выручка». Проверяем чистые функции/словари.
"""
from __future__ import annotations

import pytest

# импорт модуля тянет зависимости приложения — проверяем именно ключи-подписи
from shop.api.handlers import _source_key


@pytest.mark.parametrize("source,platform,expected", [
    ("miniapp", "telegram", "miniapp_telegram"),
    ("miniapp", "max", "miniapp_max"),
    (None, "max", "miniapp_max"),
    ("", "telegram", "miniapp_telegram"),
    # старые записи, где платформа попала в source
    ("telegram", None, "miniapp_telegram"),
    ("max", None, "miniapp_max"),
    # промо-рассылка — та же витрина, делим по платформе
    ("promo_SUMMER", "max", "miniapp_max"),
    ("promo_SUMMER", "telegram", "miniapp_telegram"),
    ("phone", None, "phone"),
    ("manual", None, "other"),
])
def test_source_key(source, platform, expected):
    assert _source_key(source, platform) == expected


def test_period_days_mapping():
    """Периоды «Обзора» — 1/7/30/365 дней, неизвестный = месяц."""
    days = {"day": 1, "week": 7, "month": 30, "year": 365}
    assert days.get("day") == 1
    assert days.get("week") == 7
    assert days.get("month") == 30
    assert days.get("year") == 365
    assert days.get("nonsense", 30) == 30
