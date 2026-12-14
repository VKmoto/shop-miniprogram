"""План источника + оркестратор прокси GET /media/{id} — без сети и без БД.

plan_source — чистая функция (tg_file / max_token / missing);
fetch_media_bytes — на ФЕЙКОВЫХ database и fetch-helpers: сеть не дёргается,
Postgres не нужен.
"""
from __future__ import annotations

import io
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from shop.media.proxy import (
    MediaDeps,
    apply_direct_max_photos,
    direct_max_photo_urls,
    RedirectInfo,
    clear_cache,
    fetch_max_url,
    fetch_media_bytes,
    fetch_tg_bytes,
    plan_source,
)

TG_ID = "AgACAgQAAxgC-test-file-id"
MAX_TOK = "4mtwu/jlqwJwSz5uYMcpHMCcn/5fqR0="


def media_row(**kw):
    base = dict(id=1, kind="photo", tg_file_id=None, max_token=None,
                messenger_mid=None, is_broken=False)
    base.update(kw)
    return SimpleNamespace(**base)


# ============================ plan_source (чистая) =====================

def test_plan_source_tg_file():
    plan = plan_source(media_row(tg_file_id=TG_ID), "telegram")
    assert plan == {"mode": "tg_file", "file_id": TG_ID}


def test_plan_source_max_token():
    plan = plan_source(media_row(max_token=MAX_TOK), "max")
    assert plan == {"mode": "max_token", "token": MAX_TOK}


def test_plan_source_missing_when_no_ids():
    assert plan_source(media_row(), "telegram") == {"mode": "missing"}
    assert plan_source(media_row(), "max") == {"mode": "missing"}


def test_plan_source_missing_when_broken():
    m = media_row(tg_file_id=TG_ID, max_token=MAX_TOK, is_broken=True)
    assert plan_source(m, "telegram") == {"mode": "missing"}
    assert plan_source(m, "max") == {"mode": "missing"}


def test_plan_source_prefers_native_platform():
    m = media_row(tg_file_id=TG_ID, max_token=MAX_TOK)
    assert plan_source(m, "telegram")["mode"] == "tg_file"
    assert plan_source(m, "max")["mode"] == "max_token"


def test_plan_source_falls_back_to_other_platform():
    # товар загружен только в TG — покупателю в MAX тоже показываем TG-байты
    m = media_row(tg_file_id=TG_ID)
    assert plan_source(m, "max") == {"mode": "tg_file", "file_id": TG_ID}
    m2 = media_row(max_token=MAX_TOK)
    assert plan_source(m2, "telegram") == {"mode": "max_token", "token": MAX_TOK}


def test_plan_source_accepts_dict():
    assert plan_source({"tg_file_id": TG_ID, "is_broken": False}, "telegram") \
        == {"mode": "tg_file", "file_id": TG_ID}
    assert plan_source({"is_broken": True, "max_token": MAX_TOK}, "max") \
        == {"mode": "missing"}


# ==================== фейковая БД (без Postgres) =======================

class FakeSession:
    def __init__(self, db):
        self.db = db

    async def get(self, model, pk):
        return self.db.rows.get(pk)

    async def scalar(self, stmt):
        return None


class FakeDatabase:
    """Минимум интерфейса shop.db.session.Database для тестов прокси."""

    def __init__(self, rows: dict[int, object] | None = None):
        self.rows = rows or {}

    @asynccontextmanager
    async def session(self):
        yield FakeSession(self)


JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x11" * 100
MP4_BYTES = b"\x00\x00\x00\x20" + b"ftyp" + b"mp42" + b"\x22" * 100


@pytest.fixture(autouse=True)
def _no_cross_test_cache():
    clear_cache()
    yield
    clear_cache()

# ============================ fetch_media_bytes ========================

async def test_fetch_media_tg_returns_bytes_and_content_type():
    db = FakeDatabase({1: media_row(id=1, tg_file_id=TG_ID)})
    calls = []

    async def fake_fetch_tg(bot, file_id):
        calls.append((bot, file_id))
        return JPEG_BYTES

    deps = MediaDeps(database=db, tg_bot="BOT", fetch_tg=fake_fetch_tg)
    result = await fetch_media_bytes(deps, 1, platform="telegram")
    assert result == (JPEG_BYTES, "image/jpeg")
    assert calls == [("BOT", TG_ID)]


async def test_fetch_media_tg_cache_hit_skips_helper():
    db = FakeDatabase({1: media_row(id=1, tg_file_id=TG_ID)})
    hits = []

    async def fake_fetch_tg(bot, file_id):
        hits.append(file_id)
        return JPEG_BYTES

    deps = MediaDeps(database=db, tg_bot="BOT", fetch_tg=fake_fetch_tg, use_cache=True)
    first = await fetch_media_bytes(deps, 1)
    second = await fetch_media_bytes(deps, 1)
    assert first == second == (JPEG_BYTES, "image/jpeg")
    assert len(hits) == 1   # второй раз — из кэша


async def test_fetch_media_max_returns_redirect():
    db = FakeDatabase({2: media_row(id=2, kind="photo", max_token=MAX_TOK,
                                    messenger_mid="m9")})

    async def fake_fetch_max(client, token, *, message_ids=None, kind="photo"):
        assert token == MAX_TOK
        # messenger_mid строки должен доходить до fetch_max как message_ids.
        assert message_ids == ["m9"]
        return "https://fs12.updatecdn.ru/mediafile/x.jpg?sign=abc"

    deps = MediaDeps(database=db, max_client="CLIENT", fetch_max=fake_fetch_max)
    result = await fetch_media_bytes(deps, 2, platform="max")
    assert isinstance(result, RedirectInfo)
    assert result.url.startswith("https://")


async def test_fetch_media_not_found_returns_none():
    db = FakeDatabase({})
    deps = MediaDeps(database=db, tg_bot="BOT", max_client="CLIENT")
    assert await fetch_media_bytes(deps, 999) is None


async def test_fetch_media_broken_returns_none():
    db = FakeDatabase({3: media_row(id=3, tg_file_id=TG_ID, is_broken=True)})
    called = False

    async def fake_fetch_tg(bot, file_id):
        nonlocal called
        called = True
        return JPEG_BYTES

    deps = MediaDeps(database=db, tg_bot="BOT", fetch_tg=fake_fetch_tg)
    assert await fetch_media_bytes(deps, 3) is None
    assert called is False


async def test_fetch_media_missing_ids_returns_none():
    db = FakeDatabase({4: media_row(id=4)})   # ни tg, ни max
    deps = MediaDeps(database=db, tg_bot="BOT", max_client="CLIENT")
    assert await fetch_media_bytes(deps, 4) is None


async def test_fetch_media_tg_failure_marks_broken_and_returns_none():
    """Файл протух в TG → helper кидает → self-heal is_broken=True + None."""
    row = media_row(id=5, tg_file_id=TG_ID)
    db = FakeDatabase({5: row})

    async def boom(bot, file_id):
        raise RuntimeError("404 file is not found")

    async def fake_mark_broken(database, media_id, *, broken=True):
        row.is_broken = broken   # имитируем UPDATE

    import shop.media.upload as upload_mod
    orig = upload_mod.mark_broken
    upload_mod.mark_broken = fake_mark_broken
    try:
        deps = MediaDeps(database=db, tg_bot="BOT", fetch_tg=boom, use_cache=False)
        assert await fetch_media_bytes(deps, 5) is None
        assert row.is_broken is True
    finally:
        upload_mod.mark_broken = orig


async def test_fetch_media_tg_without_bot_returns_none():
    db = FakeDatabase({6: media_row(id=6, tg_file_id=TG_ID)})
    deps = MediaDeps(database=db, tg_bot=None)
    assert await fetch_media_bytes(deps, 6) is None


async def test_fetch_media_max_url_none_returns_none():
    db = FakeDatabase({7: media_row(id=7, max_token=MAX_TOK)})

    async def no_url(client, token, *, message_ids=None, kind="photo"):
        return None

    deps = MediaDeps(database=db, max_client="CLIENT", fetch_max=no_url)
    assert await fetch_media_bytes(deps, 7, platform="max") is None


async def test_fetch_media_max_photo_without_mid_self_heals(monkeypatch):
    """Фото без messenger_mid (загружено до фикса): прокси публикует сообщение-
    носитель повторно по тому же токену и запоминает mid — фото начинает
    показываться без перезаливки файла."""
    import shop.db.media_repo as media_repo_mod

    row = media_row(id=21, kind="photo", max_token=MAX_TOK)
    db = FakeDatabase({21: row})
    saved: dict = {}

    async def fake_set_ids_for(session, media_id, **kw):
        saved["mid"] = kw.get("messenger_mid")
        saved["id"] = media_id
        row.messenger_mid = kw.get("messenger_mid")
        return True

    monkeypatch.setattr(media_repo_mod, "set_ids_for", fake_set_ids_for)

    class Client:
        async def send_photo_message(self, user_id, filename, token):
            assert token == MAX_TOK
            return {"message": {"body": {"mid": "m21"}}}

    async def fake_fetch_max(client, token, *, message_ids=None, kind="photo"):
        assert message_ids == ["m21"]
        return "https://fs.updatecdn.ru/img/21.jpg"

    deps = MediaDeps(database=db, max_client=Client(), fetch_max=fake_fetch_max)
    result = await fetch_media_bytes(deps, 21, platform="max")
    assert isinstance(result, RedirectInfo)
    assert saved == {"id": 21, "mid": "m21"}


async def test_fetch_media_max_photo_heal_failure_returns_none():
    """Сообщение-носитель создать не удалось → 404 (источник недоступен)."""
    row = media_row(id=22, kind="photo", max_token=MAX_TOK)
    db = FakeDatabase({22: row})

    class Client:
        async def send_photo_message(self, user_id, filename, token):
            return {"error": "attachment.not.ready"}

    async def no_url(client, token, *, message_ids=None, kind="photo"):
        return None

    deps = MediaDeps(database=db, max_client=Client(), fetch_max=no_url)
    assert await fetch_media_bytes(deps, 22, platform="max") is None


async def test_fetch_media_max_video_without_url_self_heals(monkeypatch):
    """Видео, загруженное до появления mid: /videos не дал ссылку — публикуем
    ролик в диалог владелицы и находим ссылку через GET /messages."""
    import shop.db.media_repo as media_repo_mod

    row = media_row(id=31, kind="video", max_token=MAX_TOK)
    db = FakeDatabase({31: row})
    saved: dict = {}

    async def fake_set_ids(session, media_id, **kw):
        saved.update({"id": media_id, **kw})

    monkeypatch.setattr(media_repo_mod, "set_ids_for", fake_set_ids)

    class Client:
        async def send_video_message(self, user_id, filename, token):
            # реальный ответ MAX: {"message": {"body": {"mid": ...}}}
            return {"message": {"body": {"mid": "m31"}}}

    async def fake_fetch_max(client, token, *, message_ids=None, kind="photo"):
        # до появления mid ссылки нет; после — находится
        return "https://v.example/v.mp4" if message_ids else None

    monkeypatch.setattr(
        "shop.bot.notify.owner_chat_id", lambda platform: "u:115030210", raising=False
    )

    deps = MediaDeps(
        database=db, max_client=Client(), fetch_max=fake_fetch_max,
    )
    result = await fetch_media_bytes(deps, 31, platform="max")
    # видео отдаём потоком (CDN MAX режет браузерный UA, 302 не играет)
    from shop.media.proxy import StreamInfo

    deps = MediaDeps(database=db, max_client=Client(), fetch_max=fake_fetch_max)
    result = await fetch_media_bytes(deps, 31, platform="max")
    assert isinstance(result, StreamInfo)
    assert result.url.startswith("https://")
    assert saved["id"] == 31
    assert saved["messenger_mid"] == "m31"


async def test_deps_from_app_dict_like():
    """aiohttp-приложение (dict) с app['media_deps'] тоже принимается."""
    db = FakeDatabase({8: media_row(id=8, tg_file_id=TG_ID)})
    deps = MediaDeps(database=db, tg_bot="BOT")

    async def fake_fetch_tg(bot, file_id):
        return MP4_BYTES

    deps.fetch_tg = fake_fetch_tg
    app = {"media_deps": deps}
    result = await fetch_media_bytes(app, 8)
    assert result == (MP4_BYTES, "video/mp4")


# ==================== сетевые helpers: чистый разбор ===================

async def test_fetch_tg_bytes_with_fake_bot():
    """fetch_tg_bytes принимает ЛЮБОЙ объект get_file/download_file — фейк годится."""
    class FakeBot:
        def __init__(self):
            self.got: list[str] = []

        async def get_file(self, file_id):
            self.got.append(file_id)
            return SimpleNamespace(file_path="photos/file_1.jpg")

        async def download_file(self, file_path):
            assert file_path == "photos/file_1.jpg"
            return io.BytesIO(JPEG_BYTES)

    bot = FakeBot()
    data = await fetch_tg_bytes(bot, TG_ID)
    assert data == JPEG_BYTES
    assert bot.got == [TG_ID]


async def test_fetch_tg_bytes_no_file_path_raises():
    class BadBot:
        async def get_file(self, file_id):
            return SimpleNamespace(file_path=None)

    with pytest.raises(RuntimeError):
        await fetch_tg_bytes(BadBot(), TG_ID)


async def test_fetch_max_url_from_messages_payload():
    """Реальный разбор GET /messages: ищем вложение с payload.token == token."""
    class FakeClient:
        async def get_messages(self, message_ids):
            assert message_ids == ["m1", "m2"]
            return [
                {"body": {"mid": "m1", "attachments": [
                    {"type": "inline_keyboard", "payload": {"buttons": []}},
                ]}},
                {"body": {"mid": "m2", "attachments": [
                    {"type": "image", "payload": {
                        "token": MAX_TOK,
                        "url": "https://fs.updatecdn.ru/img/9.jpg?expires=123",
                        "expires": 123,
                    }},
                ]}},
            ]

    url = await fetch_max_url(FakeClient(), MAX_TOK, message_ids=["m1", "m2"])
    assert url == "https://fs.updatecdn.ru/img/9.jpg?expires=123"


async def test_fetch_max_url_photo_token_mismatch_still_found():
    """Прод-случай: в payload сообщения свой token, а не токен из /uploads.

    Ключи вложения image: photo_id/token/url — но token не совпадает. Ссылку
    всё равно надо взять: сообщение-носитель мы создали сами, фото в нём одно.
    """
    class FakeClient:
        async def get_messages(self, message_ids):
            return [{"body": {"mid": "m1", "attachments": [
                {"type": "image", "payload": {
                    "photo_id": 123456,
                    "token": "MAX-OWN-INTERNAL-TOKEN",
                    "url": "https://fs.updatecdn.ru/img/42.jpg",
                    "expires": 999,
                }},
            ]}}]

        async def _request(self, method, path):
            raise AssertionError("для фото /videos дёргать нельзя")

    url = await fetch_max_url(FakeClient(), MAX_TOK, message_ids=["m1"])
    assert url == "https://fs.updatecdn.ru/img/42.jpg"


async def test_fetch_max_url_photo_goes_to_messages_first():
    """Фото: GET /messages находится первым; /videos/{token} для фото не дёргается.
    """
    calls: list[str] = []

    class FakeClient:
        async def get_messages(self, message_ids):
            calls.append("messages")
            return [{"body": {"mid": "m1", "attachments": [
                {"type": "image", "payload": {
                    "token": MAX_TOK, "url": "https://fs.updatecdn.ru/img/9.jpg",
                }},
            ]}}]

        async def _request(self, method, path):
            calls.append("videos")
            return {"error": "proto.payload",
                    "message": "Invalid video token: ..."}

    url = await fetch_max_url(FakeClient(), MAX_TOK, message_ids=["m1"])
    assert url == "https://fs.updatecdn.ru/img/9.jpg"
    assert calls == ["messages"]


async def test_fetch_max_url_video_from_message_payload():
    """Видео: url приходит в payload сообщения (токен может не совпадать).

    Прод-баг: разбор смотрел только вложения типа image, поэтому ролик
    «терялся» и плеер в мини-аппе оставался пустым.
    """
    class FakeClient:
        async def get_messages(self, message_ids):
            return [{"body": {"mid": "m1", "attachments": [
                {"type": "video", "payload": {"token": "OTHER", "url": "https://v/x.mp4"}},
            ]}}]

    url = await fetch_max_url(FakeClient(), MAX_TOK, message_ids=["m1"], kind="video")
    assert url == "https://v/x.mp4"


async def test_fetch_max_url_video_single_message_fallback():
    """Если списком url не пришёл — пробуем одиночное сообщение GET /messages/{id}."""
    class FakeClient:
        async def get_messages(self, message_ids):
            return [{"body": {"mid": "m1", "attachments": [
                {"type": "video", "payload": {"token": "OTHER"}},
            ]}}]

        async def _request(self, method, path):
            if path == "/messages/m1":
                return {"message": {"body": {"mid": "m1", "attachments": [
                    {"type": "video", "payload": {"token": "OTHER", "url": "https://v/y.mp4"}},
                ]}}}
            return {"error": "not.found"}

    url = await fetch_max_url(FakeClient(), MAX_TOK, message_ids=["m1"], kind="video")
    assert url == "https://v/y.mp4"


def test_max_messages_from_any_response_shape():
    """GET /messages у MAX приходит то обёрткой, то голым массивом.

    Наш _request заворачивает не-dict в {"data": ...}, поэтому разбор обязан
    понимать все формы — иначе 200-ответ «теряется» и фото не показывается.
    """
    from shop.messengers.max_client import MaxAPI

    msg = {"body": {"mid": "m1", "attachments": []}}
    assert MaxAPI._messages_from({"messages": [msg]}) == [msg]
    assert MaxAPI._messages_from({"data": [msg]}) == [msg]
    assert MaxAPI._messages_from({"data": {"messages": [msg]}}) == [msg]
    assert MaxAPI._messages_from({"result": [msg]}) == [msg]
    assert MaxAPI._messages_from({}) == []
    assert MaxAPI._messages_from({"messages": None}) == []


async def test_max_get_messages_accepts_bare_array(monkeypatch):
    """Голый массив в ответе (а не {"messages": [...]}) тоже должен читаться."""
    from shop.messengers.max_client import MaxAPI

    api = MaxAPI("test-token")
    msg = {"body": {"mid": "m1", "attachments": [
        {"type": "image", "payload": {"token": MAX_TOK, "url": "https://fs/x.jpg"}}]}}

    async def fake_request(method, path, **kwargs):
        assert path == "/messages"
        return {"data": [msg]}   # как вернул бы _request на голый массив

    monkeypatch.setattr(api, "_request", fake_request)
    assert await api.get_messages(["m1"]) == [msg]
    await api.close()


async def test_fetch_max_url_video_endpoint():
    """Видео: GET /videos/{token} (через client._request) даёт прямую ссылку.
    Для фото этот эндпоинт не дёргается вовсе — он отвечает 400."""
    class FakeClient:
        async def _request(self, method, path):
            assert method == "GET" and path == f"/videos/{MAX_TOK}"
            return {"data": {"url": "https://v.updatecdn.ru/v.mp4?sig=1"}}

        async def get_messages(self, message_ids):
            return []

    url = await fetch_max_url(FakeClient(), MAX_TOK, kind="video")
    assert url == "https://v.updatecdn.ru/v.mp4?sig=1"
    # А для фото тот же клиент ссылку не отдаёт: /videos не вызывается.
    assert await fetch_max_url(FakeClient(), MAX_TOK, kind="photo") is None


async def test_fetch_max_url_nothing_found_returns_none():
    class EmptyClient:
        async def _request(self, method, path):
            return {"error": "not.found"}

        async def get_messages(self, message_ids):
            return []

    assert await fetch_max_url(EmptyClient(), MAX_TOK, message_ids=["m"]) is None

def test_stream_slots_have_emergency_cap():
    """Аварийный потолок видеопотоков: сверх лимита — быстрый 503, не очередь."""
    from shop.media import proxy

    proxy.reset_stream_slots()
    try:
        for _ in range(proxy.MAX_CONCURRENT_STREAMS):
            assert proxy.try_acquire_stream() is True
        assert proxy.try_acquire_stream() is False
        proxy.release_stream(1024)
        assert proxy.try_acquire_stream() is True
    finally:
        proxy.reset_stream_slots()


# ==================== прямые ссылки MAX в каталоге ====================

class DirectMaxClient:
    """Фейковый MAX: пачкой отдаёт сообщения с payload.url для фото."""

    def __init__(self):
        self.calls = []

    async def get_messages(self, message_ids):
        self.calls.append(list(message_ids))
        return [
            {
                "body": {
                    "mid": mid,
                    "attachments": [
                        {"type": "image", "payload": {"token": f"t{mid}", "url": f"https://cdn.max/{mid}.jpg"}}
                    ],
                }
            }
            for mid in message_ids
        ]


async def test_direct_max_photo_urls_returns_cdn_links():
    db = FakeDatabase({
        9101: media_row(id=9101, max_token="t9101", messenger_mid="m9101"),
        9102: media_row(id=9102, max_token="t9102", messenger_mid="m9102"),
    })
    client = DirectMaxClient()
    deps = MediaDeps(database=db, max_client=client)
    got = await direct_max_photo_urls(deps, [9101, 9102])
    assert got == {
        9101: "https://cdn.max/m9101.jpg",
        9102: "https://cdn.max/m9102.jpg",
    }
    # один запрос к MAX на пачку, а не по запросу на фото
    assert len(client.calls) == 1


async def test_direct_max_photo_urls_skips_video_and_no_mid():
    db = FakeDatabase({
        # Telegram-копия не мешает: MAX-копия даёт быструю прямую ссылку
        9201: media_row(id=9201, tg_file_id=TG_ID, max_token=MAX_TOK, messenger_mid="m9201"),
        9202: media_row(id=9202, max_token=MAX_TOK, messenger_mid="m9202", kind="video"),
        9203: media_row(id=9203, max_token=MAX_TOK, messenger_mid=None),
    })
    client = DirectMaxClient()
    deps = MediaDeps(database=db, max_client=client)
    got = await direct_max_photo_urls(deps, [9201, 9202, 9203])
    assert got == {9201: "https://cdn.max/m9201.jpg"}
    assert client.calls == [["m9201"]]


async def test_apply_direct_max_photos_rewrites_photo_and_poster_not_video():
    db = FakeDatabase({
        9301: media_row(id=9301, max_token="t9301", messenger_mid="m9301"),
        9302: media_row(id=9302, max_token="t9302", messenger_mid="m9302"),
        9303: media_row(id=9303, max_token="t9303", messenger_mid="m9303", kind="video"),
    })
    deps = MediaDeps(database=db, max_client=DirectMaxClient())
    payload = {
        "products": [{
            "id": "1",
            "media": [
                {"id": "9301", "kind": "photo", "url": "/media/9301", "thumbnail_url": "/media/9301"},
                {"id": "9303", "kind": "video", "url": "/media/9303",
                 "thumbnail_url": "/media/9303", "poster_url": "/media/9302"},
            ],
        }],
    }
    await apply_direct_max_photos(deps, payload)
    media = payload["products"][0]["media"]
    assert media[0]["url"] == "https://cdn.max/m9301.jpg"
    assert media[0]["thumbnail_url"] == "https://cdn.max/m9301.jpg"
    # видео не трогаем — играет через наш поток (CDN режет браузерный UA)
    assert media[1]["url"] == "/media/9303"
    assert media[1]["poster_url"] == "https://cdn.max/m9302.jpg"


async def test_apply_direct_max_photos_falls_back_when_max_fails():
    class BrokenClient:
        async def get_messages(self, message_ids):
            raise RuntimeError("max down")

    db = FakeDatabase({9401: media_row(id=9401, max_token="t9401", messenger_mid="m9401")})
    deps = MediaDeps(database=db, max_client=BrokenClient())
    payload = {"media": [{"id": "9401", "kind": "photo", "url": "/media/9401"}]}
    await apply_direct_max_photos(deps, payload)
    assert payload["media"][0]["url"] == "/media/9401"


async def test_mirror_photo_to_max_uploads_and_returns_mid(monkeypatch):
    from shop.media import upload

    called = {}

    class FakeMaxClient:
        async def upload_image(self, filename, content):
            called["name"] = filename
            called["size"] = len(content)
            return {"token": "mirror-token"}

        async def send_photo_message(self, chat_id, filename, token):
            called["chat"] = chat_id
            called["token"] = token
            return {"message": {"body": {"mid": "mirror-mid"}}}

    monkeypatch.setattr(upload, "_max_owner_chat_int", lambda: 42)
    result = await upload.mirror_photo_to_max(JPEG_BYTES, "photo.jpg", client=FakeMaxClient())
    assert result == {"max_token": "mirror-token", "messenger_mid": "mirror-mid"}
    assert called["chat"] == 42
    assert called["size"] == len(JPEG_BYTES)
