"""Видео в товарах: определение типа, загрузка в MAX и обложка каталога.

Проверяем то, что легко сломать и трудно заметить: тип файла по сигнатуре,
вызов правильного типа загрузки MAX и то, что видео не попадает в обложку
каталога (там <img>, ролик не отрисуется).
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from shop.media.upload import detect_kind

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
# минимальный «контейнер» mp4: 4 байта размера + ftyp + brand isom
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64


def test_detect_photo():
    assert detect_kind(JPEG, "photo.jpg") == "photo"


def test_detect_video_by_content_not_name():
    # телефон может прислать видео с любым именем файла
    assert detect_kind(MP4, "IMG_1234") == "video"


def test_detect_rejects_garbage():
    assert detect_kind(b"hello world", "note.txt") is None


class _FakeAPI:
    """Подменяет сетевые вызовы MaxAPI, записывая, что именно просили."""

    def __init__(self, meta):
        self.meta = meta
        self.calls = []

    async def _request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs.get("params")))
        return self.meta

    async def _upload_file(self, meta, filename, content, mime="application/json"):
        self.calls.append(("upload", filename, mime))
        return "TOKEN123"


@pytest.mark.asyncio
async def test_max_upload_video_uses_video_type_and_returns_token():
    from shop.messengers.max_client import MaxAPI

    api = MaxAPI("test-token")
    fake = _FakeAPI({"url": "https://upload.example/x", "token": "from-uploads"})
    # подменяем только сетевую часть
    api._request = fake._request  # type: ignore[assignment]
    api._upload_file = fake._upload_file  # type: ignore[assignment]

    payload = await api.upload_video("clip.mp4", MP4)
    assert payload == {"token": "TOKEN123"}
    # первый вызов — запрос адреса загрузки с типом video
    assert fake.calls[0][1] == "/uploads"
    assert fake.calls[0][2] == {"type": "video"}
    # файл ушёл с видео-MIME
    assert fake.calls[1][2] == "video/mp4"


def _variant(vid, label, price, media=None):
    return SimpleNamespace(
        id=vid, label=label, price=Decimal(price), stock=None,
        is_active=True, media=media or [],
    )


def _media(mid, kind="photo"):
    return SimpleNamespace(id=mid, kind=kind, is_broken=False, variant_id=None)


def test_catalog_cover_supports_video():
    """Видео тоже попадает в обложку: карточка показывает первый кадр.

    Раньше видео из каталога выкидывалось — и товар, у которого загрузили
    только ролик, выглядел «без фото».
    """
    from shop.api import serialize as S

    product = SimpleNamespace(
        id=1, title="Мёд", description="", price=Decimal("450.00"), stock=None,
        category_id=None, is_active=True, position=0,
        media=[_media(1, "video"), _media(2, "photo")], variants=[],
    )
    card = S.catalog_product(product)
    assert [(m["id"], m["kind"]) for m in card["media"]] == [("1", "video"), ("2", "photo")]


def test_product_page_keeps_video():
    from shop.api import serialize as S

    product = SimpleNamespace(
        id=1, title="Мёд", description="", price=Decimal("450.00"), stock=None,
        category_id=None, is_active=True, position=0,
        media=[_media(1, "video")], variants=[],
    )
    full = S.product_full(product)
    assert [m["kind"] for m in full["media"]] == ["video"]
