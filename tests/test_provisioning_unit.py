"""Unit-тесты provisioning-хелперов (без сети и БД)."""
from __future__ import annotations

from shop.control.provisioning import build_tenant_db_url


def test_build_tenant_db_url_quotes_credentials():
    url = build_tenant_db_url("postgres", 5432, "shop_ab", "shop_ab_app", "p@ss:1")
    assert "postgres:5432/shop_ab" in url
    assert "p%40ss%3A1" in url
    assert url.startswith("postgresql://")
