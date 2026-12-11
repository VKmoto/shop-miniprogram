"""Небольшой TTL-кэш ответов API (в памяти процесса).

Зачем: каталог и список заказов — самые частые экраны, а данные меняются
редко. Кэш на десятки секунд убирает повторные запросы в БД при переходах
туда-обратно и при возврате в приложение.

Инвалидация простая и надёжная: любая запись (POST/PATCH/DELETE) сбрасывает
кэш целиком — данных мало, зато никаких «показал старое после сохранения».
"""
from __future__ import annotations

import time
from typing import Any, Optional


class TTLCache:
    def __init__(self, ttl_seconds: float, max_items: int = 200) -> None:
        self.ttl = ttl_seconds
        self.max_items = max_items
        self._items: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Optional[Any]:
        hit = self._items.get(key)
        if hit is None:
            return None
        expires_at, value = hit
        if expires_at < time.monotonic():
            self._items.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        if len(self._items) >= self.max_items:
            # выбрасываем самый старый по времени истечения
            oldest = min(self._items, key=lambda k: self._items[k][0])
            self._items.pop(oldest, None)
        self._items[key] = (time.monotonic() + self.ttl, value)

    def clear(self) -> None:
        self._items.clear()


# Каталог меняется редко, заказы — чаще: разные TTL.
catalog_cache = TTLCache(45.0)
orders_cache = TTLCache(15.0)


def invalidate_all() -> None:
    """Сбросить все кэши (вызывается после любой записи)."""
    catalog_cache.clear()
    orders_cache.clear()
