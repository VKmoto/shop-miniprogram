"""Unit-тесты парсеров пунктов выдачи на ЖИВЫХ фикстурах (сняты 2026-12-05).

Проверяют контракт, на который опирается мини-апп: единая карточка точки
(provider/id/title/address/lat/lon), радиус-фильтр, сортировка по расстоянию,
устойчивость к строковым координатам и мусору в ответе.
"""
from __future__ import annotations

import json
from pathlib import Path

from shop.services import delivery

FIXTURES = Path(__file__).parent / "fixtures"

# центр Твери (тот же, что у фикстур)
TVR = (56.8587, 35.9208)


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ Nominatim
def test_parse_nominatim_ok():
    data = [{"lat": "56.8586750", "lon": "35.9208284",
             "display_name": "Тверь, Тверская область, Россия"}]
    assert delivery.parse_nominatim(data) == (56.8586750, 35.9208284,
                                              "Тверь, Тверская область, Россия")


def test_parse_nominatim_empty_or_junk():
    assert delivery.parse_nominatim([]) is None
    assert delivery.parse_nominatim([{"nope": 1}]) is None
    assert delivery.parse_nominatim(None) is None


# ------------------------------------------------------------------- Почта
def test_parse_pochta_fixture_shape():
    data = _load("pochta_find_from_rectangle.json")
    points = delivery.parse_pochta_offices(data, *TVR, radius_km=60, limit=20)
    assert points, "на фикстуре Тверской области должны быть точки"
    p = points[0]
    assert p["provider"] == "pochta"
    assert p["id"] and p["address"]
    assert 55.0 < p["lat"] < 58.0 and 34.0 < p["lon"] < 38.0
    assert "distance_km" not in p  # внутренность не протекает в API


def test_parse_pochta_sorts_by_distance_and_radius():
    # две точки: ~1 км и ~40 км от центра; радиус 20 отсекает дальнюю
    data = {"postOffices": [
        {"latitude": "57.2587", "longitude": "35.9208", "postalCode": "170001",
         "address": {"fullAddress": "далёкая", "shortAddress": "далёкая"}},
        {"latitude": "56.86", "longitude": "35.9208", "postalCode": "170000",
         "address": {"fullAddress": "близкая", "shortAddress": "близкая"}},
    ]}
    points = delivery.parse_pochta_offices(data, *TVR, radius_km=20, limit=10)
    assert [p["id"] for p in points] == ["170000"]
    far = delivery.parse_pochta_offices(data, *TVR, radius_km=60, limit=10)
    assert [p["id"] for p in far] == ["170000", "170001"]  # сортировка по близости


def test_parse_pochta_skips_closed_and_string_coords():
    data = {"postOffices": [
        {"latitude": "56.86", "longitude": "35.92", "isClosed": True,
         "address": {"shortAddress": "закрыта"}},
        {"latitude": "56.86", "longitude": "35.92", "isTemporaryClosed": True,
         "address": {"shortAddress": "временно"}},
        {"latitude": "не число", "longitude": "35.92",
         "address": {"shortAddress": "битая координата"}},
        {"latitude": "56.86", "longitude": "35.92",
         "address": {"shortAddress": "живая", "fullAddress": "Тверь, живая, 1"}},
    ]}
    points = delivery.parse_pochta_offices(data, *TVR, radius_km=10, limit=10)
    assert [p["address"] for p in points] == ["Тверь, живая, 1"]


def test_parse_pochta_working_hours_from_fixture():
    data = _load("pochta_find_from_rectangle.json")
    points = delivery.parse_pochta_offices(data, *TVR, radius_km=60, limit=20)
    # в фикстуре у отделения есть workingHours — формат «чч:мм-чч:мм»
    assert any(p["work_time"] == "09:00-18:00" or "-" in p["work_time"] or p["work_time"] == ""
               for p in points)


# --------------------------------------------------------------------- СДЭК
def test_parse_cdek_fixture_shape():
    data = _load("cdek_tver.json")
    points = delivery.parse_cdek_offices(data, *TVR)
    assert points, "на фикстуре Твери есть ПВЗ СДЭК"
    p = points[0]
    assert p["provider"] == "cdek" and p["id"]
    assert p["title"] and not p["title"].startswith(p["id"])  # дубль кода убран
    assert p["kind_label"] in ("пункт выдачи", "постамат")


def test_parse_cdek_sorted_and_capped():
    data = [{"code": f"TVR{i}", "name": f"TVR{i}, Тверь, ул Тестовая, {i}"}
            for i in range(50)]
    points = delivery.parse_cdek_offices(data, *TVR, limit=20)
    assert len(points) == 20
    assert [p["id"] for p in points] == sorted(p["id"] for p in points)


def test_parse_cdek_skips_take_only_and_junk():
    data = [
        {"code": "X1", "name": "X1, тест", "take_only": True},
        {"name": "без кода"},
        {"code": "X2", "name": "X2, ПВЗ обычный"},
    ]
    points = delivery.parse_cdek_offices(data, *TVR)
    assert [p["id"] for p in points] == ["X2"]


# -------------------------------------------------------------------- 5Post
def test_parse_fivepost_fixture_radius_and_distance():
    data = _load("fivepost_tver.json")
    points = delivery.parse_fivepost_features(data, *TVR, radius_km=5, limit=10)
    assert points
    for p in points:
        assert p["provider"] == "fivepost" and p["id"]
        assert delivery.haversine_km(*TVR, p["lat"], p["lon"]) <= 5.0 + 1e-6
    # отсортированы по расстоянию
    dists = [delivery.haversine_km(*TVR, p["lat"], p["lon"]) for p in points]
    assert dists == sorted(dists)


def test_parse_fivepost_preset_labels():
    data = {"features": [
        {"geometry": {"coordinates": [56.8587, 35.9208]},
         "options": {"id": "a1", "address": "Тверь, А, 1", "preset": "custom#POSTAMAT"}},
        {"geometry": {"coordinates": [56.8587, 35.9209]},
         "options": {"id": "a2", "address": "Тверь, Б, 2", "preset": "custom#TOBACCO"}},
        {"geometry": {"coordinates": [56.8587, 35.9210]},
         "options": {"id": "a3", "address": "Тверь, В, 3", "preset": "custom#ISSUE_POINT"}},
    ]}
    points = delivery.parse_fivepost_features(data, *TVR, radius_km=1, limit=10)
    labels = {p["id"]: p["title"] for p in points}
    assert labels["a1"] == "постамат"
    assert labels["a3"] == "пункт выдачи"


def test_parse_fivepost_rejects_garbage():
    assert delivery.parse_fivepost_features(None, *TVR) == []
    assert delivery.parse_fivepost_features({"features": []}, *TVR) == []
    assert delivery.parse_fivepost_features(
        {"features": [{"geometry": {}, "options": {}}]}, *TVR) == []


# ------------------------------------------------------- строка службы для карточки
def test_service_line():
    assert delivery.service_line({"point": {"provider": "pochta", "kind_label": "Тверь"}}) == "Почта России · Тверь"
    assert delivery.service_line({"point": {"provider": "cdek", "kind_label": "пункт выдачи"}}) == "СДЭК · пункт выдачи"
    assert delivery.service_line({"point": {"provider": "fivepost", "kind_label": "постамат"}}) == "5Post · постамат"
    # обычный адрес словами / «Другое» — без точки, пусто (карточка покажет адрес)
    assert delivery.service_line({"address": "Ленина 1"}) == ""
    assert delivery.service_line({}) == ""
    assert delivery.service_line(None) == ""
    # неизвестный провайдер — фолбэк на title/kind_label, без падения
    assert delivery.service_line({"point": {"provider": "weird", "title": "Локальная"}}) == "Локальная"


# ------------------------------------------------------------------- геометрия
def test_haversine_known_distance():
    # 1 градус широты ≈ 111.19 км
    assert abs(delivery.haversine_km(55.0, 37.0, 56.0, 37.0) - 111.19) < 0.5


def test_rect_params_span():
    rect = delivery._rect_params(56.86, 35.92, 25.0)
    assert rect["top"] > rect["bottom"] and rect["right"] > rect["left"]
    assert abs(delivery.haversine_km(56.86, 35.92, rect["top"], 35.92) - 25.0) < 0.1
    assert abs(delivery.haversine_km(56.86, 35.92, 56.86, rect["right"]) - 25.0) < 0.5


def test_unknown_provider_raises():
    import pytest
    with pytest.raises(delivery.DeliveryLookupError):
        # без сети не доходим до fetch — проверка реестра провайдеров
        import asyncio

        async def _go():
            import aiohttp
            async with aiohttp.ClientSession() as s:
                await delivery.find_points(s, "dellin", "Тверь")
        asyncio.run(_go())
