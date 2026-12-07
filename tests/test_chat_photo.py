"""Фото в чат: загрузка через upload_chat_photo и view сообщения.

Сети/БД нет: адаптер — фейк (как в test_media_upload), message_view — чистый.
Главное: байты транзитом уходят в мессенджер, а возвращаем/храним ТОЛЬКО id.
"""
from __future__ import annotations

from datetime import datetime, timezone as tz
from types import SimpleNamespace

import pytest

from shop.media.upload import MediaUploadError, upload_chat_photo
from shop.messengers.base import MediaRef
from shop.services import chat as chat_svc

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100


class FakeAdapter:
    def __init__(self, platform="telegram", *, fail: Exception | None = None, ref=None):
        self.platform = platform
        self.fail = fail
        self.ref = ref
        self.calls: list[tuple] = []

    async def upload_media(self, data, filename, kind, owner_chat_id):
        self.calls.append((data, filename, kind, owner_chat_id))
        if self.fail:
            raise self.fail
        if self.ref is not None:
            return self.ref
        if self.platform == "max":
            return MediaRef(kind="photo", max_token="max-photo-1")
        return MediaRef(kind="photo", tg_file_id="tg-photo-1")

    async def close(self):
        pass


async def test_upload_chat_photo_tg_returns_file_id_only():
    ad = FakeAdapter("telegram")
    ref = await upload_chat_photo(
        data=JPEG, filename="IMG_1.jpg", platform="telegram",
        owner_chat_id="111", adapter=ad,
    )
    assert ad.calls == [(JPEG, "IMG_1.jpg", "photo", "111")]
    assert ref == {
        "kind": "photo", "tg_file_id": "tg-photo-1",
        "max_token": None, "messenger_mid": None,
    }


async def test_upload_chat_photo_max_keeps_messenger_mid():
    """mid сообщения-носителя нужен, чтобы мини-апп получил ссылку на фото.

    Без него GET /messages нечем запросить (а /videos берёт только видео-токены),
    и фото в чате не отображалось бы.
    """
    ad = FakeAdapter("max", ref=MediaRef(kind="photo", max_token="max-photo-2",
                                       messenger_mid="mid.777"))
    ref = await upload_chat_photo(
        data=JPEG, filename="a.png", platform="max", owner_chat_id="u:9", adapter=ad,
    )
    assert ref["max_token"] == "max-photo-2"
    assert ref["messenger_mid"] == "mid.777"


async def test_upload_chat_photo_max_returns_token():
    ad = FakeAdapter("max")
    ref = await upload_chat_photo(
        data=JPEG, filename="a.png", platform="max", owner_chat_id="u:9", adapter=ad,
    )
    assert ref["max_token"] == "max-photo-1" and ref["tg_file_id"] is None


async def test_upload_chat_photo_rejects_bad_file():
    ad = FakeAdapter("telegram")
    with pytest.raises(MediaUploadError):
        await upload_chat_photo(data=b"not-an-image", filename="x.txt", platform="telegram", adapter=ad)
    assert ad.calls == []  # валидация раньше загрузки в сеть


async def test_upload_chat_photo_no_id_is_error():
    ad = FakeAdapter("telegram", ref=MediaRef(kind="photo"))
    with pytest.raises(MediaUploadError):
        await upload_chat_photo(data=JPEG, filename="x.jpg", platform="telegram", adapter=ad)


def test_message_view_includes_signed_photo_url():
    m = SimpleNamespace(
        id=123, author="buyer", text="", is_system=False,
        created_at=datetime(2026, 12, 5, tzinfo=tz.utc),
        photo_tg_file_id="tg-photo-1", photo_max_token=None, photo_platform="telegram",
    )
    v = chat_svc.message_view(m)
    assert v["photo_url"].startswith("/api/chat/photo/123?p=telegram&t=")


def test_message_view_no_photo_no_url():
    m = SimpleNamespace(
        id=1, author="owner", text="ок", is_system=False,
        created_at=datetime(2026, 12, 5, tzinfo=tz.utc),
        photo_tg_file_id=None, photo_max_token=None, photo_platform=None,
    )
    assert "photo_url" not in chat_svc.message_view(m)
