"""Юнит-тесты разбора окружения для регистрации текущего магазина."""
from __future__ import annotations

import pytest

from shop.control.seed import (
    current_shop_bots,
    current_shop_seed,
    parse_database_url,
)


def test_parse_database_url_decodes_password():
    db = parse_database_url("postgresql://shop:p%40ss%3A1@postgres:5432/shop")
    assert db.host == "postgres"
    assert db.port == 5432
    assert db.name == "shop"
    assert db.user == "shop"
    assert db.password == "p@ss:1"


def test_parse_database_url_rejects_bad_scheme():
    with pytest.raises(ValueError):
        parse_database_url("sqlite:///tmp/shop.db")


def test_current_shop_bots_only_present_platforms():
    bots = current_shop_bots({
        "TELEGRAM_BOT_TOKEN": "tg-token",
        "TELEGRAM_OWNER_ID": "42",
        "MAX_BOT_TOKEN": "",
        "MAX_OWNER_ID": "7",
        "WEBHOOK_SECRET": "webhook-secret",
    })
    assert [b.platform for b in bots] == ["telegram"]
    assert bots[0].owner_id == "42"
    assert bots[0].webhook_secret == "webhook-secret"


def test_current_shop_seed_defaults_and_features(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://shop:pw@postgres:5432/shop")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-token")
    monkeypatch.setenv("TELEGRAM_OWNER_ID", "42")
    monkeypatch.delenv("MAX_BOT_TOKEN", raising=False)
    monkeypatch.setenv("WEBHOOK_SECRET", "webhook-secret")
    monkeypatch.setenv("SHOP_FEATURES", '{"agent_api": true}')
    monkeypatch.setenv("SHOP_SLUG", "shop")

    seed = current_shop_seed()
    assert seed.slug == "shop"
    assert seed.subdomain == "shop"
    assert seed.db.name == "shop"
    assert seed.features == {"agent_api": True}
    assert [b.platform for b in seed.bots] == ["telegram"]


def test_current_shop_seed_requires_bot():
    with pytest.raises(ValueError):
        current_shop_seed({
            "DATABASE_URL": "postgresql://shop:pw@postgres:5432/shop",
            "SHOP_SLUG": "shop",
        })
