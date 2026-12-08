"""Выгрузка остатков: строки и CSV (Excel-совместимость)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from shop.services import stock_export as ex


def _variant(label: str, price: str, stock, active=True):
    return SimpleNamespace(label=label, price=Decimal(price), stock=stock, is_active=active)


def _product(title: str, price: str = "100.00", stock=None, variants=None, active=True):
    return SimpleNamespace(
        id=1, title=title, price=Decimal(price), stock=stock,
        is_active=active, variants=variants or [],
    )


def test_product_without_variants_is_one_row():
    rows = ex.stock_rows([_product("Мёд", price="450.00", stock=7)])
    assert rows == [{
        "product_id": "1", "title": "Мёд", "variant": "",
        "price": "450.00", "stock": 7, "is_active": True,
    }]


def test_product_with_variants_gives_row_per_variant():
    p = _product("Шоколад", variants=[
        _variant("100 г", "350.00", 20),
        _variant("1 кг", "2800.00", None),
    ])
    rows = ex.stock_rows([p])
    assert [r["variant"] for r in rows] == ["100 г", "1 кг"]
    assert rows[1]["stock"] is None


def test_inactive_variants_skipped():
    p = _product("Шоколад", variants=[
        _variant("100 г", "350.00", 5),
        _variant("Старая", "300.00", 1, active=False),
    ])
    assert [r["variant"] for r in ex.stock_rows([p])] == ["100 г"]


def test_csv_has_bom_semicolon_and_readable_stock():
    rows = ex.stock_rows([
        _product("Мёд", price="450.00", stock=0),
        _product("Уксус", variants=[_variant("250 мл", "380.00", None)]),
    ])
    csv = ex.build_stock_csv(rows)
    assert csv.startswith("\ufeff")            # Excel не покажет «кракозябры»
    assert csv.splitlines()[0].endswith("Остаток;Статус")
    assert "нет в наличии" in csv
    assert "под заказ" in csv
    assert "250 мл" in csv


def test_csv_marks_hidden_products():
    rows = ex.stock_rows([_product("Скрытый", stock=3, active=False)])
    assert "скрыт" in ex.build_stock_csv(rows)


def test_filename_has_date():
    assert ex.stock_filename(datetime(2026, 12, 9, tzinfo=timezone.utc)) == "stock-2026-12-09.csv"
