"""Международная локализация (i18n) — пользовательские строки вне кода (PLAN Этап 10).

Все тексты бот-слоя (приветствия, уведомления, кнопки, тосты, лейблы статусов)
живут в `src/shop/i18n/<locale>.json` (плоский словарь `ключ → шаблон`).
Код обращается только по ключу через `t()`, поэтому перевод/правка формулировок
не требуют правок Python.

Дизайн (принципы переняты из city-marketplace-bot, но упрощены под наш объём):
- `t(key, **params)` — шаблон `{param}` через str.format; отсутствующий ключ →
  сам ключ (не падает, видно на проде какой ключ не заведён).
- Локаль выбирается один раз глобально (`set_locale`); по умолчанию `ru`.
  Задел под `en.json` — тот же набор ключей, переключение без правок кода.
- Фолбэк: если ключа нет в текущей локали, берём из дефолтной (`ru`), потом сам ключ.
- Никаких тяжёлых зависимостей (gettext/babel) — JSON + форматирование.

Важно про деньги/единицы: символы «₽», «МБ» и пр. оставляем ВНУТРИ шаблонов,
а не склеиваем в коде — иначе перевод «Итого» потеряет валюту.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any, Optional

# Словари живут в src/shop/i18n/<locale>.json — на уровень ВВЕРХ от этого модуля
# (модуль лежит в src/shop/kit/, словари в src/shop/i18n/).
_I18N_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "i18n")
DEFAULT_LOCALE = "ru"
_FALLBACK_LOCALE = "ru"

# Глобальная локаль процесса. Меняется через set_locale (env I18N_LOCALE в config).
_locale: str = DEFAULT_LOCALE


def set_locale(locale: str) -> None:
    """Выбрать активную локаль (например 'en'). Пустая/неточная → дефолт ru."""
    global _locale
    _locale = (locale or DEFAULT_LOCALE).strip() or DEFAULT_LOCALE


def get_locale() -> str:
    return _locale


@lru_cache(maxsize=8)
def _catalog(locale: str) -> dict[str, str]:
    path = os.path.join(_I18N_DIR, f"{locale}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return {k: str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _lookup(key: str) -> Optional[str]:
    """Текст ключа: текущая локаль → фолбэк-локаль → None."""
    val = _catalog(_locale).get(key)
    if val is None and _locale != _FALLBACK_LOCALE:
        val = _catalog(_FALLBACK_LOCALE).get(key)
    return val


def t(key: str, **params: Any) -> str:
    """Перевод ключа с подстановкой {param}. Нет ключа → сам ключ (без падения)."""
    template = _lookup(key)
    if template is None:
        return key
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, IndexError):
        # Неполный набор плейсхолдеров — вернём сырой шаблон, чтобы не ронять UI.
        return template


# ---- склонение дней (для напоминаний): 1 день / 2-4 дня / 5+ дней
def _plural(n: int, one: str, few: str, many: str) -> str:
    mod10, mod100 = n % 10, n % 100
    if mod10 == 1 and mod100 != 11:
        return t(one)
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return t(few)
    return t(many)


def days_unit(n: int) -> str:
    return _plural(n, "unit.day.one", "unit.day.few", "unit.day.many")


def hours_unit(n: int) -> str:
    return _plural(n, "unit.hour.one", "unit.hour.few", "unit.hour.many")


# ---- лейбл статуса заказа (DoD: переключение локали — без правок кода)
# Резолвится В МОМЕНТ ВЫЗОВА из активной локали, а не из модульного dict, иначе
# смена локали не подействовала бы на уже собранные лейблы. Нет ключа → сам код
# статуса (не падает).
def status_label(status: Any) -> str:
    code = status.value if hasattr(status, "value") else str(status)
    val = _lookup(f"status.{code}")
    return val if val is not None else code
