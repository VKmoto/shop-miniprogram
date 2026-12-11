"""TTL-кэш ответов API: попадания, истечение и сброс после записи."""
from __future__ import annotations

import time

from shop.api.cache import TTLCache, catalog_cache, invalidate_all, orders_cache


def test_cache_hit_and_expire():
    cache = TTLCache(ttl_seconds=0.05)
    cache.set("k", {"v": 1})
    assert cache.get("k") == {"v": 1}
    time.sleep(0.08)
    assert cache.get("k") is None


def test_cache_clear():
    cache = TTLCache(ttl_seconds=10)
    cache.set("a", 1)
    cache.clear()
    assert cache.get("a") is None


def test_invalidate_all_clears_both():
    catalog_cache.set("x", {"products": []})
    orders_cache.set("y", {"orders": []})
    invalidate_all()
    assert catalog_cache.get("x") is None
    assert orders_cache.get("y") is None


def test_cache_limits_size():
    cache = TTLCache(ttl_seconds=10, max_items=3)
    for i in range(5):
        cache.set(f"k{i}", i)
    # держим не больше трёх записей
    assert sum(1 for i in range(5) if cache.get(f"k{i}") is not None) <= 3
