"""Загрузка медиа (shop.media.upload) — на ФЕЙКОВЫХ адаптере и БД.

Сети и Postgres нет: адаптер записывает upload_media и возвращает MediaRef,
database — dict-хранилище с interface .session()/get/add/flush.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from shop.db.models import Product, ProductMedia
from shop.media.upload import (
    MediaUploadError,
    _mirror_to_max,
    _mirror_to_tg,
    backfill_tg_copies,
    delete_media,
    mark_broken,
    replace_media,
    save_product_media,
    save_promo_cover,
)
from shop.messengers.base import MediaRef

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
MP4 = b"\x00\x00\x00\x20" + b"ftyp" + b"mp42" + b"\x00" * 100


# ------------------------------- фейки ---------------------------------

class FakeAdapter:
    """Пишет вызовы upload_media, возвращает MediaRef по платформе."""

    def __init__(self, platform="telegram", *, fail: Exception | None = None):
        self.platform = platform
        self.fail = fail
        self.calls: list[tuple] = []
        self.closed = False

    async def upload_media(self, data, filename, kind, owner_chat_id):
        self.calls.append((data, filename, kind, owner_chat_id))
        if self.fail:
            raise self.fail
        if self.platform == "max":
            return MediaRef(kind=kind, max_token="max-token-123", messenger_mid="m9")
        return MediaRef(kind=kind, tg_file_id="tg-file-123")

    async def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, db):
        self.db = db
        self.added: list = []

    async def get(self, model, pk):
        if model is Product:
            return self.db.products.get(pk)
        if model is ProductMedia:
            return self.db.media_rows.get(pk)
        return None

    async def scalar(self, stmt):
        return None   # func.max(sort_order) → None → next_sort_order=0

    def add(self, obj):
        self.added.append(obj)
        self.db.next_id += 1
        obj.id = self.db.next_id
        self.db.media_rows[obj.id] = obj

    async def flush(self):
        pass


class FakeDatabase:
    def __init__(self, *, products=None, media_rows=None):
        self.products = products if products is not None else {7: SimpleNamespace(id=7)}
        self.media_rows: dict[int, object] = media_rows if media_rows is not None else {}
        self.next_id = 100

    @asynccontextmanager
    async def session(self):
        yield FakeSession(self)


# --------------------------- save_product_media ------------------------

async def test_save_photo_tg_stores_media_row():
    """Фото из TG: tg_file_id есть, MAX-копия не нужна (max_token уже пуст —
    но зеркалирование в MAX всё равно происходит, если он включён)."""
    db = FakeDatabase()
    adapter = FakeAdapter("telegram")
    result = await save_product_media(
        db, product_id=7, data=JPEG, filename="miod.jpg",
        kind="photo", platform="telegram", owner_chat_id="111", adapter=adapter,
    )
    assert adapter.calls == [(JPEG, "miod.jpg", "photo", "111")]
    assert result["kind"] == "photo"
    assert result["product_id"] == 7
    assert result["tg_file_id"] == "tg-file-123"
    # MAX-копия не создавалась (нет токена/owner-id в тестах) → max_token пуст
    assert result["max_token"] is None
    # строка реально добавлена в «БД»
    stored = db.media_rows[result["id"]]
    assert stored.product_id == 7 and stored.tg_file_id == "tg-file-123"
    assert stored.is_broken is False


async def test_save_photo_max_uses_token():
    db = FakeDatabase()
    adapter = FakeAdapter("max")
    result = await save_product_media(
        db, product_id=7, data=JPEG, filename="trava.png",
        kind="photo", platform="max", owner_chat_id="u:222", adapter=adapter,
    )
    assert result["max_token"] == "max-token-123"
    assert result["tg_file_id"] is None
    # messenger_mid (mid сообщения-носителя) должен сохраниться в строке —
    # по нему прокси потом найдёт свежий url фото через GET /messages.
    assert result["messenger_mid"] == "m9"
    assert adapter.calls[0][3] == "u:222"
    stored = db.media_rows[result["id"]]
    assert stored.messenger_mid == "m9"


async def test_save_rejects_oversize_before_adapter():
    """Валидация отсекает большой файл ДО обращения к адаптеру (экономия сети)."""
    db = FakeDatabase()
    adapter = FakeAdapter()
    big = JPEG + b"\x00" * (10 * 1024 * 1024)   # >10 МБ
    with pytest.raises(MediaUploadError) as ei:
        await save_product_media(
            db, product_id=7, data=big, filename="big.jpg",
            kind="photo", platform="telegram", owner_chat_id="1", adapter=adapter,
        )
    assert "слишком большое" in str(ei.value)
    assert adapter.calls == []            # до сети не дошли
    assert db.media_rows == {}            # и в БД ничего не легло


async def test_save_rejects_bad_signature():
    db = FakeDatabase()
    adapter = FakeAdapter()
    with pytest.raises(MediaUploadError) as ei:
        await save_product_media(
            db, product_id=7, data=b"GIF89a" + b"\x00" * 50, filename="a.gif",
            kind="photo", platform="telegram", owner_chat_id="1", adapter=adapter,
        )
    assert "не похож на фото" in str(ei.value)
    assert adapter.calls == []


async def test_save_rejects_unknown_kind():
    db = FakeDatabase()
    with pytest.raises(MediaUploadError):
        await save_product_media(
            db, product_id=7, data=JPEG, filename="a.jpg",
            kind="audio", platform="telegram", owner_chat_id="1",
            adapter=FakeAdapter(),
        )


async def test_save_product_not_found():
    db = FakeDatabase(products={})   # товаров нет
    with pytest.raises(LookupError):
        await save_product_media(
            db, product_id=404, data=JPEG, filename="a.jpg",
            kind="photo", platform="telegram", owner_chat_id="1",
            adapter=FakeAdapter(),
        )


async def test_save_adapter_error_becomes_media_upload_error():
    db = FakeDatabase()
    adapter = FakeAdapter(fail=RuntimeError("telegram timed out"))
    with pytest.raises(MediaUploadError) as ei:
        await save_product_media(
            db, product_id=7, data=JPEG, filename="a.jpg",
            kind="photo", platform="telegram", owner_chat_id="1", adapter=adapter,
        )
    assert "не удалось загрузить медиа в telegram" in str(ei.value)


async def test_save_adapter_without_ids_raises():
    """Мессенджер вернул пустой MediaRef — это ошибка, строку не заводим."""
    class EmptyAdapter:
        platform = "telegram"

        async def upload_media(self, data, filename, kind, owner_chat_id):
            return MediaRef(kind=kind)   # ни tg_file_id, ни max_token

    db = FakeDatabase()
    with pytest.raises(MediaUploadError) as ei:
        await save_product_media(
            db, product_id=7, data=JPEG, filename="a.jpg",
            kind="photo", platform="telegram", owner_chat_id="1",
            adapter=EmptyAdapter(),
        )
    assert "не вернул идентификатор" in str(ei.value)
    assert db.media_rows == {}


async def test_save_owner_chat_id_resolved_from_platform():
    """owner_chat_id не передан → берём из bot.notify.owner_chat_id(platform)."""
    db = FakeDatabase()
    adapter = FakeAdapter()
    await save_product_media(
        db, product_id=7, data=JPEG, filename="a.jpg",
        kind="photo", platform="telegram", adapter=adapter,
    )
    from shop.bot.notify import owner_chat_id
    assert adapter.calls[0][3] == owner_chat_id("telegram")


async def test_save_sort_order_increments():
    """sort_order: следующий за максимумом (тут fake.scalar=None → 0 и 0)."""
    db = FakeDatabase()
    r1 = await save_product_media(
        db, product_id=7, data=JPEG, filename="a.jpg",
        kind="photo", platform="telegram", owner_chat_id="1", adapter=FakeAdapter(),
    )
    assert r1["sort_order"] == 0


# ------------------------------ replace_media --------------------------

async def test_replace_media_updates_identifiers_keeps_id(monkeypatch):
    """Новые байты → новый идентификатор поверх ТОГО ЖЕ id строки (ссылки /media/{id}
    не меняются) + снятие is_broken (self-heal)."""
    import shop.db.media_repo as mr

    row = SimpleNamespace(id=55, product_id=7, kind="photo", sort_order=3,
                          tg_file_id="old", max_token=None, messenger_mid=None,
                          is_broken=True)
    db = FakeDatabase(media_rows={55: row})
    seen: dict = {}

    async def fake_set_ids_for(session, media_id, *, tg_file_id=None,
                               max_token=None, messenger_mid=None, is_broken=None):
        seen["args"] = (media_id, tg_file_id, max_token, messenger_mid, is_broken)
        row.tg_file_id = tg_file_id
        row.max_token = max_token
        row.messenger_mid = messenger_mid
        if is_broken is not None:
            row.is_broken = is_broken
        return True

    monkeypatch.setattr(mr, "set_ids_for", fake_set_ids_for)

    adapter = FakeAdapter()
    result = await replace_media(
        db, media_id=55, data=JPEG, filename="new.jpg",
        platform="telegram", owner_chat_id="1", adapter=adapter,
    )
    assert result["id"] == 55
    assert row.tg_file_id == "tg-file-123"   # идентификатор подменён
    assert row.is_broken is False             # self-heal при перезагрузке
    assert adapter.calls[0][2] == "photo"     # kind взят из строки
    assert seen["args"] == (55, "tg-file-123", None, None, False)


async def test_replace_media_not_found():
    db = FakeDatabase(media_rows={})
    with pytest.raises(LookupError):
        await replace_media(
            db, media_id=999, data=JPEG, filename="a.jpg",
            platform="telegram", owner_chat_id="1", adapter=FakeAdapter(),
        )


async def test_replace_media_rejects_bad_file_before_upload():
    row = SimpleNamespace(id=55, product_id=7, kind="photo", sort_order=0,
                          tg_file_id="t", max_token=None, is_broken=False)
    db = FakeDatabase(media_rows={55: row})
    adapter = FakeAdapter()
    with pytest.raises(MediaUploadError):
        await replace_media(
            db, media_id=55, data=b"not a file at all", filename="x.mp4",
            platform="telegram", owner_chat_id="1", adapter=adapter,
        )
    assert adapter.calls == []


# ------------------------------ delete / mark_broken -------------------

async def test_delete_media_removes_row(monkeypatch):
    """delete_media делегирует media_repo.delete_media (DELETE-запрос там)."""
    import shop.db.media_repo as mr

    db = FakeDatabase()
    seen = {}

    async def fake_delete(session, media_id):
        seen["media_id"] = media_id
        return True

    monkeypatch.setattr(mr, "delete_media", fake_delete)
    assert await delete_media(db, media_id=9) is True
    assert seen["media_id"] == 9


async def test_mark_broken_sets_flag(monkeypatch):
    """mark_broken — self-heal: ставит is_broken через media_repo.set_broken."""
    import shop.db.media_repo as mr

    db = FakeDatabase()
    seen = {}

    async def fake_set_broken(session, media_id, broken=True):
        seen["args"] = (media_id, broken)
        return True

    monkeypatch.setattr(mr, "set_broken", fake_set_broken)
    assert await mark_broken(db, 9) is True
    assert seen["args"] == (9, True)


async def test_mark_broken_false_clears_flag(monkeypatch):
    import shop.db.media_repo as mr

    db = FakeDatabase()
    seen = {}

    async def fake_set_broken(session, media_id, broken=True):
        seen["args"] = (media_id, broken)
        return True

    monkeypatch.setattr(mr, "set_broken", fake_set_broken)
    assert await mark_broken(db, 9, broken=False) is True
    assert seen["args"] == (9, False)


# ------------------------------ save_promo_cover -----------------------
# Обложка промо: товар не нужен (product_id=None), байты грузим в обе платформы,
# в строке должны быть и tg_file_id (для TG), и max_token (для MAX).

def _cover_factory(platform):
    return FakeAdapter(platform)


async def test_save_promo_cover_both_platforms_one_row():
    db = FakeDatabase()
    adapters: list[FakeAdapter] = []

    def factory(platform):
        ad = FakeAdapter(platform)
        adapters.append(ad)
        return ad

    result = await save_promo_cover(
        db, data=JPEG, filename="cover.jpg",
        platforms=("telegram", "max"),
        owner_chat_ids={"telegram": "1", "max": "u:2"},
        adapter_factory=factory,
    )
    # обе платформы дёрнуты, обе закрыты
    assert [a.platform for a in adapters] == ["telegram", "max"]
    assert all(a.closed for a in adapters)
    # строка одна, product_id=None, оба идентификатора на месте
    assert result["product_id"] is None
    assert result["kind"] == "photo"
    assert result["tg_file_id"] == "tg-file-123"
    assert result["max_token"] == "max-token-123"
    stored = db.media_rows[result["id"]]
    assert stored.product_id is None
    assert stored.tg_file_id == "tg-file-123" and stored.max_token == "max-token-123"


async def test_save_promo_cover_only_one_platform_ok():
    """Одна включённая платформа (например только TG) — обложка всё равно создаётся."""
    db = FakeDatabase()
    result = await save_promo_cover(
        db, data=JPEG, filename="cover.jpg",
        platforms=("telegram",),
        owner_chat_ids={"telegram": "1"},
        adapter_factory=_cover_factory,
    )
    assert result["tg_file_id"] == "tg-file-123"
    assert result["max_token"] is None


async def test_save_promo_cover_rejects_bad_file_before_adapter():
    db = FakeDatabase()
    called = []

    def factory(platform):
        called.append(platform)
        return FakeAdapter(platform)

    with pytest.raises(MediaUploadError):
        await save_promo_cover(
            db, data=b"not a file", filename="x.mp4",
            platforms=("telegram",),
            owner_chat_ids={"telegram": "1"},
            adapter_factory=factory,
        )
    assert called == []          # валидация ДО сети
    assert db.media_rows == {}


async def test_save_promo_cover_no_platform():
    db = FakeDatabase()
    with pytest.raises(MediaUploadError):
        await save_promo_cover(
            db, data=JPEG, filename="cover.jpg",
            platforms=(), owner_chat_ids={},
            adapter_factory=_cover_factory,
        )


async def test_save_promo_cover_no_identifier_returns_error():
    """Ни одна платформа не вернула идентификатор → MediaUploadError, строки нет."""
    db = FakeDatabase()

    class DeadAdapter:
        async def upload_media(self, data, filename, kind, owner_chat_id):
            return MediaRef(kind="photo")   # ни tg_file_id, ни max_token

        async def close(self):
            pass

    with pytest.raises(MediaUploadError):
        await save_promo_cover(
            db, data=JPEG, filename="cover.jpg",
            platforms=("telegram",), owner_chat_ids={"telegram": "1"},
            adapter_factory=lambda platform: DeadAdapter(),
        )
    assert db.media_rows == {}


async def test_save_promo_cover_default_owner_chat_ids():
    """owner_chat_ids не передан → берём из notify.owner_chat_id(platform)."""
    db = FakeDatabase()
    seen: list[tuple] = []

    def factory(platform):
        ad = FakeAdapter(platform)
        orig = ad.upload_media  # сохранить оригинал ДО подмены (иначе рекурсия)

        async def wrapped(data, filename, kind, owner_chat_id):
            seen.append((platform, owner_chat_id))
            return await orig(data, filename, kind, owner_chat_id)

        ad.upload_media = wrapped  # type: ignore[method-assign]
        return ad

    from shop.bot.notify import owner_chat_id
    await save_promo_cover(
        db, data=JPEG, filename="cover.jpg",
        platforms=("telegram", "max"),
        adapter_factory=factory,
    )
    assert ("telegram", owner_chat_id("telegram")) in seen
    assert ("max", owner_chat_id("max")) in seen


# --------------------------- двустороннее зеркалирование ----------------

class FakeMaxClient:
    """Фейк MaxAPI для _fetch_media_bytes: отдаёт ссылку на фото/видео."""

    def __init__(self, *, photo_url="https://max.example/photo.jpg",
                 video_url="https://max.example/video.mp4"):
        self.photo_url = photo_url
        self.video_url = video_url
        self.calls: list[tuple] = []

    async def get_messages(self, message_ids):
        self.calls.append(("messages", list(message_ids)))
        return [{"body": {"attachments": [
            {"type": "image", "payload": {"token": "t", "url": self.photo_url}}
        ]}}]

    async def _request(self, method, path, **kwargs):
        # GET /videos/{token} — ссылка на видео (вложенный объект urls)
        self.calls.append(("request", path))
        return {"data": {"urls": {"mp4_720": self.video_url}}}


class FakeTgBot:
    """Фейк aiogram Bot: get_file/download_file для fetch_tg_bytes."""

    def __init__(self, data: bytes):
        self.data = data
        self.calls: list[str] = []

    async def get_file(self, file_id):
        self.calls.append(file_id)
        return SimpleNamespace(file_path="photos/file_1.jpg")

    async def download_file(self, file_path):
        from io import BytesIO

        self.calls.append(file_path)
        return BytesIO(self.data)


async def test_mirror_to_tg_uploads_when_enabled(monkeypatch):
    """_mirror_to_tg зальёт байты в Telegram и вернёт tg_file_id."""
    from shop.media import upload as up

    monkeypatch.setattr(up, "telegram_bot_token", lambda: "tg-token")
    monkeypatch.setattr(up, "telegram_owner_id", lambda: 777)
    # owner_chat_id резолвится из tenant-контекста — подмените его напрямую
    import shop.bot.notify as notify
    monkeypatch.setattr(notify, "owner_chat_id", lambda platform: "777")

    seen: list[tuple] = []

    class FakeTgAdapter:
        async def upload_media(self, data, filename, kind, owner_chat_id):
            seen.append((data, filename, kind, owner_chat_id))
            return MediaRef(kind=kind, tg_file_id="tg-mirror-1")

        async def close(self):
            pass

    # _mirror_to_tg создаёт TelegramAdapter импортом внутри функции — подмените его
    import shop.messengers.telegram as tg_mod
    monkeypatch.setattr(tg_mod, "TelegramAdapter", FakeTgAdapter)

    result = await up._mirror_to_tg(JPEG, "photo.jpg", "photo")
    assert result == {"tg_file_id": "tg-mirror-1"}
    assert seen == [(JPEG, "photo.jpg", "photo", "777")]


async def test_mirror_to_tg_disabled_returns_none(monkeypatch):
    """Выключенный Telegram (нет токена) — зеркалирование пропускается."""
    from shop.media import upload as up

    monkeypatch.setattr(up, "telegram_bot_token", lambda: "")
    assert await up._mirror_to_tg(JPEG, "photo.jpg", "photo") is None


async def test_mirror_to_max_uses_upload_media(monkeypatch):
    """_mirror_to_max зальёт байты в MAX через upload_media (с mid сообщения)."""
    from shop.media import upload as up

    monkeypatch.setattr(up, "max_bot_token", lambda: "max-token")
    monkeypatch.setattr(up, "max_owner_id", lambda: 123)

    seen: list[tuple] = []

    class FakeMaxAdapter:
        async def upload_media(self, data, filename, kind, owner_chat_id):
            seen.append((data, filename, kind, owner_chat_id))
            return MediaRef(kind=kind, max_token="mx-1", messenger_mid="m5")

        async def close(self):
            pass

    import shop.messengers.max as max_mod
    monkeypatch.setattr(max_mod, "MaxAdapter", FakeMaxAdapter)

    result = await up._mirror_to_max(JPEG, "photo.jpg")
    assert result == {"max_token": "mx-1", "messenger_mid": "m5"}
    assert seen[0][0] == JPEG


async def test_fetch_media_bytes_photo_via_mid(monkeypatch):
    """Байты фото достаются из MAX по messenger_mid (GET /messages)."""
    from shop.media import upload as up

    client = FakeMaxClient()
    ref = SimpleNamespace(kind="photo", messenger_mid="m1", max_token="tok")
    monkeypatch.setattr(
        "shop.media.proxy.fetch_remote_bytes",
        lambda url: _coro(b"jpeg-bytes"),
    )
    data = await up._fetch_media_bytes(ref, client, kind="photo")
    assert data == b"jpeg-bytes"
    assert client.calls == [("messages", ["m1"])]


async def test_fetch_media_bytes_video_via_token(monkeypatch):
    """Байты видео достаются из MAX по токену (GET /videos/{token})."""
    from shop.media import upload as up

    client = FakeMaxClient()
    ref = SimpleNamespace(kind="video", messenger_mid=None, max_token="vtok")
    monkeypatch.setattr(
        "shop.media.proxy.fetch_remote_bytes",
        lambda url: _coro(b"mp4-bytes"),
    )
    data = await up._fetch_media_bytes(ref, client, kind="video")
    assert data == b"mp4-bytes"
    assert ("request", "/videos/vtok") in client.calls


async def _coro(value):
    return value


async def test_backfill_tg_copies_creates_tg_file_id(monkeypatch):
    """Бэкфилл: строка с max_token и без tg_file_id получает tg_file_id."""
    from shop.media import upload as up

    row = SimpleNamespace(
        id=5, kind="photo", tg_file_id=None, max_token="tok5",
        messenger_mid="m5", is_broken=False,
    )

    class FakeScalars:
        def all(self):
            return [row]

    class FakeSession:
        async def scalars(self, stmt):
            return FakeScalars()

        async def get(self, model, pk):
            return row

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    deps = SimpleNamespace(max_client=FakeMaxClient(), database=FakeDb())

    async def fake_fetch(ref, client, kind="photo"):
        return JPEG

    async def fake_mirror(data, filename, kind="photo"):
        return {"tg_file_id": "tg-backfill-5"}

    monkeypatch.setattr(up, "_fetch_media_bytes", fake_fetch)
    monkeypatch.setattr(up, "_mirror_to_tg", fake_mirror)
    monkeypatch.setattr(up.asyncio, "sleep", _noop_async)

    made = await up.backfill_tg_copies(deps, limit=10)
    assert made == 1
    assert row.tg_file_id == "tg-backfill-5"


async def test_backfill_tg_copies_idempotent(monkeypatch):
    """Строка УЖЕ с tg_file_id — бэкфилл её не трогает (запрос не вернёт строк)."""
    from shop.media import upload as up

    row = SimpleNamespace(
        id=6, kind="photo", tg_file_id="existing", max_token="tok6",
        messenger_mid="m6", is_broken=False,
    )

    class FakeScalars:
        def all(self):
            return []   # запрос по tg_file_id IS NULL не находит эту строку

    class FakeSession:
        async def scalars(self, stmt):
            return FakeScalars()

    class FakeDb:
        @asynccontextmanager
        async def session(self):
            yield FakeSession()

    deps = SimpleNamespace(max_client=FakeMaxClient(), database=FakeDb())
    made = await up.backfill_tg_copies(deps, limit=10)
    assert made == 0
    assert row.tg_file_id == "existing"


async def _noop_async(*args, **kwargs):
    return None
