"""Unit-тесты чистых builders уведомлений владельцу (без сети и БД)."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from shop.bot import notify
from shop.messengers.base import ButtonError, ButtonSpec


# ------------------------------------------------------------------ фикстуры
def _fake_order():
    """Order-подобный объект (SimpleNamespace) со снапшот-позициями."""
    item1 = SimpleNamespace(title_snap="Мёд гречишный 500г",
                            price_snap=Decimal("180.00"), qty=1)
    item2 = SimpleNamespace(title_snap="Пастила яблочная",
                            price_snap=Decimal("75.50"), qty=2)
    return SimpleNamespace(
        number="#2026-000001", status="new",
        customer_name="Мария", customer_phone="+7 900 000-00-00",
        total=Decimal("331.00"),
        items=[item1, item2],
        delivery={"address": "Москва, ул. Садовая, 1", "comment": "позвонить заранее"},
        comment="", source="miniapp", platform="telegram",
    )


# ------------------------------------------------------------------ snapshot
def test_snapshot_basic_fields():
    snap = notify.order_snapshot_from_order(_fake_order())
    assert snap["number"] == "#2026-000001"
    assert snap["customer_name"] == "Мария"
    assert snap["total"] == "331.00"          # строка money(), не float
    assert snap["status_label"] == "Новый"
    assert snap["items"][0]["price_snap"] == "180.00"
    assert snap["items"][0]["qty"] == 1
    assert isinstance(snap["items"][0]["qty"], int)
    assert snap["items"][1]["price_snap"] == "75.50"


def test_snapshot_handles_missing_items_and_status():
    order = SimpleNamespace(number="#2026-000009", status="unknown_status",
                            total=None, customer_name="", customer_phone="",
                            delivery=None, comment="", source="", platform="")
    snap = notify.order_snapshot_from_order(order)
    assert snap["items"] == []
    assert snap["total"] == "0.00"
    assert snap["status_label"] == "unknown_status"   # фолбэк на сырую строку


# ------------------------------------------------------------------ текст
def test_owner_order_text_contains_key_data():
    snap = notify.order_snapshot_from_order(_fake_order())
    text = notify.build_owner_order_text(snap)
    assert "2026-000001" in text
    assert "Мария" in text
    assert "+7 900 000-00-00" in text
    assert "331.00" in text
    assert "Мёд гречишный 500г ×1" in text
    assert "Пастила яблочная ×2" in text
    assert "Москва, ул. Садовая, 1" in text
    assert "позвонить заранее" in text
    assert "miniapp" in text


def test_owner_order_text_no_address_still_builds():
    snap = notify.order_snapshot_from_order(_fake_order())
    snap["delivery"] = {}
    snap["customer_phone"] = ""
    text = notify.build_owner_order_text(snap)
    assert "Адрес" not in text
    assert "Мария" in text
    assert "Итого: 331.00" in text


# ------------------------------------------------------------------ кнопки
def test_owner_order_buttons_fit_64_bytes():
    rows = notify.build_owner_order_buttons("#2026-000001")
    assert len(rows) == 1 and len(rows[0]) == 2
    actions = {b.payload["a"] for b in rows[0]}
    assert actions == {"appr", "rej"}
    # Обе кнопки проходят лимит Telegram callback_data (64 байта) — не бросает.
    for b in rows[0]:
        assert isinstance(b, ButtonSpec) and b.kind == "callback"
        data = b.callback_data()          # выстрелит ButtonError если >64
        assert len(data.encode("utf-8")) <= 64
        assert b.payload["n"] == "2026-000001"   # номер без '#'


def test_owner_order_buttons_long_number_guard():
    # Демонстрируем, что проверка лимита реально подключена: огромный payload валится.
    huge = ButtonSpec(kind="callback", text="x",
                      payload={"a": "appr", "n": "9" * 200})
    with pytest.raises(ButtonError):
        huge.callback_data()


# ------------------------------------------------------------------ номер
def test_number_helpers():
    assert notify._bare("#2026-000001") == "2026-000001"
    assert notify._bare("2026-000001") == "2026-000001"
    assert notify._full_number("2026-000001") == "#2026-000001"
    assert notify._full_number("#2026-000001") == "#2026-000001"


# ------------------------------------------------------------------ owner_chat_id
def test_owner_chat_id_platforms():
    assert notify.owner_chat_id("telegram") == str(notify.config.TELEGRAM_OWNER_ID)
    assert notify.owner_chat_id("max").startswith("u:")
