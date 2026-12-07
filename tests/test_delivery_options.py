"""Варианты доставки: значения по умолчанию, когда владелица их не настраивала.

Прод-баг: в настройках список был пуст, и на оформлении покупатель видел только
системный «Другое» — выбрать курьера или ПВЗ было нельзя.
"""
from shop.api.handlers import DEFAULT_DELIVERY_OPTIONS, delivery_options_or_default


def test_empty_setting_returns_defaults():
    assert delivery_options_or_default([]) == DEFAULT_DELIVERY_OPTIONS
    assert delivery_options_or_default(None) == DEFAULT_DELIVERY_OPTIONS
    assert delivery_options_or_default({}) == DEFAULT_DELIVERY_OPTIONS


def test_defaults_cover_text_and_point_kinds():
    kinds = {o["kind"] for o in DEFAULT_DELIVERY_OPTIONS}
    # обычные способы (адрес словами) и службы с выбором ПВЗ
    assert "text" in kinds
    assert {"pochta", "cdek", "fivepost"} <= kinds
    # у каждого варианта есть id и человеческое название
    for opt in DEFAULT_DELIVERY_OPTIONS:
        assert opt["id"] and opt["label"]


def test_owner_list_is_used_verbatim():
    own = [{"id": "d1", "label": "Своя доставка", "approx_price": "0.00", "kind": "text"}]
    assert delivery_options_or_default(own) == own


def test_broken_rows_are_dropped():
    raw = [{"label": "без id"}, {"id": "ok", "label": "Ок"}]
    assert delivery_options_or_default(raw) == [{"id": "ok", "label": "Ок"}]
    # список целиком битый → возвращаем значения по умолчанию
    assert delivery_options_or_default([{"label": "без id"}]) == DEFAULT_DELIVERY_OPTIONS


def test_defaults_are_copies():
    """Наружу отдаём копии: правка ответа не должна менять константу."""
    got = delivery_options_or_default([])
    got[0]["label"] = "испорчено"
    assert DEFAULT_DELIVERY_OPTIONS[0]["label"] != "испорчено"
