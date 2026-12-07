"""Варианты доставки: значения по умолчанию, когда владелица их не настраивала.

Прод-баг: в настройках список был пуст, и на оформлении покупатель видел только
системный «Другое» — выбрать курьера или ПВЗ было нельзя.
"""
from shop.api.handlers import (
    DEFAULT_DELIVERY_OPTIONS,
    delivery_kind_of,
    delivery_options_or_default,
)


def test_empty_setting_returns_defaults():
    assert delivery_options_or_default([]) == DEFAULT_DELIVERY_OPTIONS
    assert delivery_options_or_default(None) == DEFAULT_DELIVERY_OPTIONS
    assert delivery_options_or_default({}) == DEFAULT_DELIVERY_OPTIONS


def test_defaults_cover_text_and_point_kinds():
    kinds = {o["kind"] for o in DEFAULT_DELIVERY_OPTIONS}
    # обычные способы (адрес словами), самовывоз (адрес не нужен) и службы с ПВЗ
    assert "text" in kinds
    assert "pickup" in kinds
    assert {"pochta", "cdek", "fivepost"} <= kinds
    # у каждого варианта есть id и человеческое название
    for opt in DEFAULT_DELIVERY_OPTIONS:
        assert opt["id"] and opt["label"]


def test_kind_resolves_from_defaults_when_settings_empty():
    """Прод-баг: настройки пусты, а option_id приходит из вариантов по умолчанию.

    Раньше такой выбор отвечал 400 «не выбирает ПВЗ» — подбор отделения не
    работал ни у одной службы.
    """
    assert delivery_kind_of("d-cdek", []) == "cdek"
    assert delivery_kind_of("d-pochta", None) == "pochta"
    assert delivery_kind_of("d-fivepost", {}) == "fivepost"
    assert delivery_kind_of("d-courier", []) == "text"
    assert delivery_kind_of("d-pickup", []) == "pickup"
    assert delivery_kind_of("нет-такого", []) == ""


def test_kind_prefers_owner_settings():
    own = [{"id": "d-cdek", "label": "Своя", "kind": "text"}]
    assert delivery_kind_of("d-cdek", own) == "text"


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
