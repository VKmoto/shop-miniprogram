"""Фасовки в сериализации: цена «от», список фасовок, фото фасовки отдельно."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from shop.api import serialize as S


def _media(mid: int, variant_id=None):
    return SimpleNamespace(id=mid, kind="photo", is_broken=False, variant_id=variant_id)


def _variant(vid: int, label: str, price: str, stock=None, media=None, active=True):
    return SimpleNamespace(
        id=vid, label=label, price=Decimal(price), stock=stock,
        is_active=active, media=media or [],
    )


def _product(**over):
    base = dict(
        id=1, title="Шоколад", description="", price=Decimal("350.00"), stock=None,
        category_id=None, is_active=True, position=0,
        media=[_media(10)], variants=[],
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_catalog_uses_min_variant_price():
    p = _product(variants=[
        _variant(1, "100 г", "350.00"),
        _variant(2, "1 кг", "2800.00"),
    ])
    card = S.catalog_product(p)
    assert card["price"] == "350.00"
    assert card["has_variants"] is True


def test_catalog_without_variants_keeps_product_price():
    card = S.catalog_product(_product())
    assert card["price"] == "350.00"
    assert card["has_variants"] is False


def test_product_full_lists_variants_with_own_media():
    p = _product(variants=[
        _variant(1, "Конфеты, 100 г", "800.00", stock=5, media=[_media(20, variant_id=1)]),
        _variant(2, "Плитка, 100 г", "600.00"),
    ], media=[_media(10), _media(20, variant_id=1)])
    d = S.product_full(p)
    assert d["has_variants"] is True
    assert [v["label"] for v in d["variants"]] == ["Конфеты, 100 г", "Плитка, 100 г"]
    # галерея товара = фото товара + фото фасовок (без дублей)
    assert [m["id"] for m in d["media"]] == ["10", "20"]
    assert [m["id"] for m in d["variants"][0]["media"]] == ["20"]
    # фото фасовки отдаётся с обоими полями: галерее нужен url
    assert d["variants"][0]["media"][0]["url"].startswith("/media/")


def test_owner_sees_inactive_variants():
    p = _product(variants=[
        _variant(1, "100 г", "350.00"),
        _variant(2, "Старая фасовка", "300.00", active=False),
    ])
    owner = S.owner_product(p)
    buyer = S.product_full(p)
    assert len(owner["variants"]) == 2
    assert len(buyer["variants"]) == 1


def test_catalog_cover_includes_variant_photos():
    """Обложка каталога = первое фото из общего списка (товар + фасовки).

    Прод-баг: фото были только у фасовок, и товар в каталоге показывался без
    картинки — карточка брала media товара, а там было пусто.
    """
    p = _product(media=[], variants=[
        _variant(1, "100 г", "350.00", media=[_media(20, variant_id=1)]),
        _variant(2, "1 кг", "2800.00", media=[_media(21, variant_id=2)]),
    ])
    card = S.catalog_product(p)
    assert [m["id"] for m in card["media"]] == ["20", "21"]
    assert card["media"][0]["thumbnail_url"] == "/media/20"


def test_catalog_shows_product_photo_first():
    p = _product(media=[_media(10)], variants=[
        _variant(1, "100 г", "350.00", media=[_media(20, variant_id=1)]),
    ])
    card = S.catalog_product(p)
    assert [m["id"] for m in card["media"]] == ["10", "20"]


def test_catalog_caps_slides():
    """Для свайпа по обложке хватает пяти фото — не раздуваем ответ каталога."""
    p = _product(media=[_media(i) for i in range(10, 20)])
    assert len(S.catalog_product(p)["media"]) == 5


def test_media_keeps_upload_order_video_last():
    """Новое медиа идёт в конец: видео не должно само прыгать на обложку."""
    p = _product(media=[
        SimpleNamespace(id=30, kind="photo", is_broken=False, variant_id=None, sort_order=0),
        SimpleNamespace(id=31, kind="photo", is_broken=False, variant_id=None, sort_order=1),
        SimpleNamespace(id=32, kind="video", is_broken=False, variant_id=None, sort_order=2),
    ])
    d = S.product_full(p)
    assert [m["id"] for m in d["media"]] == ["30", "31", "32"]
    # обложка каталога = первое загруженное медиа
    assert S.catalog_product(p)["media"][0]["id"] == "30"


def test_video_poster_is_hidden_and_exposed_as_poster_url():
    """Постер видео — отдельная строка, в галерее её нет, но она даёт первый кадр."""
    video = SimpleNamespace(
        id=40, kind="video", is_broken=False, variant_id=None, sort_order=0,
        is_poster=False, poster_for_id=None,
    )
    poster = SimpleNamespace(
        id=41, kind="photo", is_broken=False, variant_id=None, sort_order=0,
        is_poster=True, poster_for_id=40,
    )
    p = _product(media=[video, poster])
    d = S.product_full(p)
    # постер не попал в галерею
    assert [m["id"] for m in d["media"]] == ["40"]
    # но у видео есть первый кадр
    assert d["media"][0]["poster_url"] == "/media/41"
    assert S.catalog_product(p)["media"][0]["poster_url"] == "/media/41"


def test_min_price_ignores_inactive_variants():
    p = _product(variants=[
        _variant(1, "100 г", "350.00"),
        _variant(2, "Акция", "100.00", active=False),
    ])
    assert S.catalog_product(p)["price"] == "350.00"
