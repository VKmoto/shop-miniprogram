"""Unit-тесты сервиса чата: чистые builders (без сети и БД).

Карточка заказа — первое сообщение чата; формат проверяем на готовом snapshot.
Деньги — строки "0.00" (фронт не парсит float). Тексты — из i18n (ru по умолчанию).
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from shop.services import chat as chat_svc


def _order():
    return SimpleNamespace(
        number="#2026-000007",
        customer_name="Мария", customer_phone="+7 900 000-00-00",
        total=Decimal("331.00"), comment="",
        delivery={"address": "ул. Ленина 1", "comment": "позвонить заранее"},
        items=[
            SimpleNamespace(title_snap="Мёд гречишный 0,5", price_snap=Decimal("120.50"), qty=2),
            SimpleNamespace(title_snap="Пастила", price_snap=Decimal("90.00"), qty=1),
        ],
    )


def test_card_snapshot_money_as_strings():
    snap = chat_svc.order_card_snapshot(_order())
    assert snap["number"] == "#2026-000007"
    assert snap["total"] == "331.00"                      # строка, не float
    assert snap["items"][0]["price"] == "120.50"
    assert snap["items"][0]["qty"] == 2


def test_card_text_has_all_parts():
    text = chat_svc.build_order_card_text(chat_svc.order_card_snapshot(_order()))
    assert "#2026-000007" in text
    assert "Мария" in text
    assert "Мёд гречишный 0,5" in text and "×2" in text and "120.50" in text
    assert "331.00" in text
    assert "ул. Ленина 1" in text
    assert "позвонить заранее" in text


def test_card_text_minimal_snapshot():
    """Пустой snapshot не должен ронять builder — только заголовок и итог."""
    text = chat_svc.build_order_card_text({"number": "#1", "total": "0.00"})
    assert "#1" in text
    assert "0.00" in text


def test_card_text_shows_service_when_pvz_chosen():
    """Выбранный ПВЗ → в карточке видна служба (а не только адрес точки)."""
    order = _order()
    order.delivery = {
        "address": "Тверь, пр-т Победы, 1",
        "comment": "",
        "point": {"provider": "cdek", "kind_label": "пункт выдачи"},
    }
    text = chat_svc.build_order_card_text(chat_svc.order_card_snapshot(order))
    assert "СДЭК" in text
    assert "Тверь, пр-т Победы, 1" in text


def test_message_view_shape():
    from datetime import datetime, timezone as tz
    m = SimpleNamespace(id=5, author="buyer", text="привет", is_system=False,
                        created_at=datetime(2026, 12, 4, tzinfo=tz.utc))
    v = chat_svc.message_view(m)
    assert v["id"] == "5" and v["author"] == "buyer" and v["text"] == "привет"
    assert v["is_system"] is False and v["created_at"].startswith("2026-12-04")
