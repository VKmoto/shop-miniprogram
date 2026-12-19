"""Unit-тесты services.promo — ЧИСТЫЕ builders и оркестраторы на фейках (без сети/PG).

build_promo_text / build_promo_buttons / resolve_promo_source — синхронно/без БД.
send_promo_to_owner / publish_to_max_targets — на FakeDispatcher/FakeDatabase:
проверяем, что отправка идёт ТОЛЬКО через submit_notify, собираются правильные
text/buttons/chat_id, считается сводка sent/pinned/errors. promo_repo.get и
catalog_repo.get_media подменяем monkeypatch'ем (БД не трогаем).
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from shop import config
from shop.messengers.base import ButtonError
from shop.services import promo as ps
from shop.db import promo_repo
from shop.db import catalog_repo


# ------------------------------------------------------------------ фейки
class FakeApi:
    def __init__(self, platform="telegram", me_id="1", me_username="shop_bot",
                 pin_ok=True):
        self.platform = platform
        self._me = (me_id, me_username)
        self.sent: list[dict] = []
        self.media_sent: list[dict] = []
        self.group_sent: list[dict] = []
        self.pinned: list[tuple[str, str]] = []
        self._pin_ok = pin_ok

    async def get_me(self):
        return self._me

    async def send_text(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return f"m{len(self.sent)}"

    async def send_media(self, chat_id, media, caption="", buttons=None):
        self.media_sent.append({"chat_id": chat_id, "media": media,
                                "caption": caption, "buttons": buttons})
        return f"md{len(self.media_sent)}"

    async def send_media_group(self, chat_id, media, caption=""):
        self.group_sent.append({"chat_id": chat_id, "media": media, "caption": caption})
        return f"mg{len(self.group_sent)}"

    async def pin(self, chat_id, message_id):
        self.pinned.append((chat_id, str(message_id)))
        return self._pin_ok


class FakeDispatcher:
    """Записывает submit_notify(platform, fn) и исполняет fn на FakeApi указанной платформы."""
    def __init__(self, api_factory=None):
        self.calls: list[tuple[str, object]] = []
        self._api_factory = api_factory or (lambda platform: FakeApi(platform=platform))
        self.apis: list[FakeApi] = []
        self._coros: list = []

    def submit_notify(self, platform, fn):
        self.calls.append((platform, fn))
        api = self._api_factory(platform)
        self.apis.append(api)
        # Эмуляция run_until_complete в loop воркера: собираем корутины fn(api)
        # и исполняем все в drain() (мы уже в async-тесте, вложенный loop не нужен).
        self._coros.append(fn(api))
        return True

    async def drain(self):
        """Дождаться ВСЕХ корутин, поставленных submit_notify (эмуляция воркера)."""
        while self._coros:
            await self._coros.pop(0)


class FakeDatabase:
    def __init__(self, session_value=None):
        self._session_value = session_value if session_value is not None else SimpleNamespace()

    def session(self):
        @asynccontextmanager
        async def _cm():
            yield self._session_value
        return _cm()


def _promo(code="promo_abcd1234", text="Мёд к чаю!", cover=None, targets=None, active=True):
    return SimpleNamespace(
        id=7, code=code, text=text, cover_media_id=cover,
        targets=targets or [], is_active=active,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )


def _enable_both_platforms(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "test-token", raising=False)
    monkeypatch.setattr(config, "TELEGRAM_OWNER_ID", 777, raising=False)
    monkeypatch.setattr(config, "MAX_BOT_TOKEN", "maxtok", raising=False)
    monkeypatch.setattr(config, "MAX_OWNER_ID", 888, raising=False)
    monkeypatch.setattr(config, "WEBHOOK_URL", "https://example.amveracloud.com", raising=False)


# ------------------------------------------------------------------ text
def test_build_promo_text_passthrough_and_default():
    assert ps.build_promo_text("  Привет, мёд!  ") == "Привет, мёд!"
    assert "лавку" in ps.build_promo_text("")          # пустой → дефолтный
    assert ps.build_promo_text("🍯 Акция") == "🍯 Акция"


# ------------------------------------------------------------------ ссылка вместо кнопки
async def test_build_promo_link_telegram_bot_deeplink():
    api = FakeApi(platform="telegram")
    link = await ps.build_promo_link(api, "promo_abcd1234")
    assert link == "https://t.me/shop_bot?startapp=promo_abcd1234"


async def test_build_promo_link_max_bot_deeplink():
    ps._ME_CACHE.clear()
    api = FakeApi(platform="max", me_username="my_shop_bot")
    link = await ps.build_promo_link(api, "promo_zzz")
    assert link == "https://max.ru/my_shop_bot?startapp=promo_zzz"
    ps._ME_CACHE.clear()


async def test_build_promo_link_without_username_empty():
    ps._ME_CACHE.clear()
    api = FakeApi(platform="telegram", me_username="")
    assert await ps.build_promo_link(api, "promo_x") == ""
    ps._ME_CACHE.clear()


def test_build_promo_message_appends_link():
    msg = ps.build_promo_message("Мёд к чаю!", "https://t.me/shop_bot?startapp=promo_x")
    assert msg.startswith("Мёд к чаю!")
    assert "https://t.me/shop_bot?startapp=promo_x" in msg
    assert "лавку" in ps.build_promo_message("", "")  # пустой текст → дефолт


# ------------------------------------------------------------------ resolve_promo_source
def test_resolve_promo_source_valid():
    assert ps.resolve_promo_source("promo_abcd1234") == "promo_abcd1234"
    assert ps.resolve_promo_source("  promo_X-1  ") == "promo_X-1"


def test_resolve_promo_source_invalid():
    assert ps.resolve_promo_source(None) is None
    assert ps.resolve_promo_source("") is None
    assert ps.resolve_promo_source("shop") is None         # без префикса
    assert ps.resolve_promo_source("promo_") is None        # пустой хвост
    assert ps.resolve_promo_source("promo_bad space") is None  # недопустимые символы
    assert ps.resolve_promo_source("promo_" + "a" * 40) is None  # слишком длинно


def test_is_promo_code():
    assert ps.is_promo_code("promo_ok123") is True
    assert ps.is_promo_code("ok123") is False


# ------------------------------------------------------------------ normalize_promo_code
def test_normalize_promo_code_variants():
    bare = ps.normalize_promo_code("summer")
    assert bare == "promo_summer"
    prefixed = ps.normalize_promo_code("promo_summer")
    assert prefixed == "promo_summer"
    empty = ps.normalize_promo_code("")
    assert empty.startswith("promo_") and len(empty) > len("promo_")
    # мусор (с пробелом) → генерация нового, валидного
    bogus = ps.normalize_promo_code("bad code!")
    assert bogus.startswith("promo_") and " " not in bogus


# ------------------------------------------------------------------ resolve_promo_source_from_db
async def test_resolve_promo_source_from_db(monkeypatch):
    async def _by_code(session, code):
        if code == "promo_live":
            return _promo(code="promo_live", active=True)
        if code == "promo_dead":
            return _promo(code="promo_dead", active=False)
        return None
    monkeypatch.setattr(promo_repo, "get_by_code", _by_code)

    assert await ps.resolve_promo_source_from_db(None, "promo_live") == "promo_live"
    assert await ps.resolve_promo_source_from_db(None, "promo_dead") is None
    assert await ps.resolve_promo_source_from_db(None, "promo_missing") is None
    assert await ps.resolve_promo_source_from_db(None, "shop") is None


# ------------------------------------------------------------------ send_promo_to_owner
async def test_send_promo_to_owner_dispatches_both(monkeypatch):
    """Классическое промо БЕЗ обложки: задачи ставятся, но НЕ отправляются.

    Проверка «есть ли медиа» выполнена при создании промо; здесь отправка не
    дублирует её и не подменяет фото текстом — медиа нет, сообщение не уходит.
    """
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo()))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))

    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    # поставили задачи на обе платформы
    platforms = sorted(p for p, _ in disp.calls)
    assert platforms == ["max", "telegram"]
    assert ok is True
    await disp.drain()

    # ни текст, ни медиа не отправлены — промо без медиа не уходит
    for api in disp.apis:
        assert api.sent == []
        assert api.media_sent == []
    ps._ME_CACHE.clear()


async def test_send_promo_to_owner_skips_disabled_platform(monkeypatch):
    # MAX выключен (MAX_BOT_TOKEN пусто) → только telegram
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "test-token", raising=False)
    monkeypatch.setattr(config, "TELEGRAM_OWNER_ID", 777, raising=False)
    monkeypatch.setattr(config, "MAX_BOT_TOKEN", "", raising=False)
    monkeypatch.setattr(config, "MAX_OWNER_ID", 888, raising=False)
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo()))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))

    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    assert [p for p, _ in disp.calls] == ["telegram"]
    assert ok is True
    await disp.drain()


async def test_send_promo_to_owner_not_found(monkeypatch):
    _enable_both_platforms(monkeypatch)
    async def _none(session, pid):
        return None
    monkeypatch.setattr(promo_repo, "get", _none)
    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=99)
    assert ok is False
    assert disp.calls == []


async def test_send_promo_to_owner_uses_cover_media(monkeypatch):
    """TG-обложка: tg_file_id есть, max_token нет → TG отправит media,
    MAX — НЕ отправит (нет max_token, промо без медиа не уходит)."""
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    media = SimpleNamespace(is_broken=False, kind="photo",
                            tg_file_id="fid", max_token=None)
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo(cover=42)))
    monkeypatch.setattr(catalog_repo, "get_media",
                        lambda session, mid: _submit_coro(media))

    disp = FakeDispatcher()
    await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    await disp.drain()
    tg_api = next(a for a in disp.apis if a.platform == "telegram")
    assert tg_api.media_sent and tg_api.media_sent[0]["chat_id"] == "777"
    assert "https://t.me/shop_bot?startapp=promo_abcd1234" in tg_api.media_sent[0]["caption"]
    max_api = next(a for a in disp.apis if a.platform == "max")
    # у обложки нет max_token → MAX НЕ отправляет (промо без медиа запрещено)
    assert max_api.media_sent == [] and max_api.sent == []
    ps._ME_CACHE.clear()


# ------------------------------------------------------------------ publish_to_max_targets
async def test_publish_counts_sent_pinned(monkeypatch):
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    targets = [
        {"platform": "max", "chat_id": "c1", "pinned": True},
        {"platform": "max", "chat_id": "c2", "pinned": True},
        {"platform": "telegram", "chat_id": "ignored"},   # не MAX — пропускаем
    ]
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo(targets=targets)))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))

    disp = FakeDispatcher()
    result = await ps.publish_to_max_targets(disp, FakeDatabase(), promo_id=7)
    await disp.drain()
    assert result["sent"] == 2
    assert result["pinned"] == 2
    assert result["errors"] == []
    # обе заявки — на платформу max
    assert [p for p, _ in disp.calls] == ["max", "max"]
    ps._ME_CACHE.clear()


async def test_publish_pins_via_adapter(monkeypatch):
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    targets = [{"platform": "max", "chat_id": "c1", "pinned": True}]
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo(targets=targets)))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))

    disp = FakeDispatcher()
    await ps.publish_to_max_targets(disp, FakeDatabase(), promo_id=7)
    await disp.drain()
    max_api = disp.apis[0]
    assert max_api.sent and max_api.sent[0]["chat_id"] == "c1"
    assert "https://max.ru/shop_bot?startapp=promo_abcd1234" in max_api.sent[0]["text"]
    assert max_api.sent[0]["buttons"] is None
    # pin вызван на полученный mid (m1)
    assert max_api.pinned and max_api.pinned[0][0] == "c1"
    ps._ME_CACHE.clear()


async def test_publish_empty_chat_id_is_error(monkeypatch):
    _enable_both_platforms(monkeypatch)
    targets = [{"platform": "max", "chat_id": "", "pinned": True}]
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo(targets=targets)))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))
    disp = FakeDispatcher()
    result = await ps.publish_to_max_targets(disp, FakeDatabase(), promo_id=7)
    assert result["sent"] == 0
    assert result["errors"] and "chat_id" in result["errors"][0]


async def test_publish_not_found(monkeypatch):
    async def _none(session, pid):
        return None
    monkeypatch.setattr(promo_repo, "get", _none)
    disp = FakeDispatcher()
    result = await ps.publish_to_max_targets(disp, FakeDatabase(), promo_id=99)
    assert result["sent"] == 0 and result["errors"]


async def test_publish_no_dispatcher(monkeypatch):
    _enable_both_platforms(monkeypatch)
    targets = [{"platform": "max", "chat_id": "c1", "pinned": True}]
    monkeypatch.setattr(promo_repo, "get",
                        lambda session, pid: _submit_coro(_promo(targets=targets)))
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _submit_coro(None))
    result = await ps.publish_to_max_targets(object(), FakeDatabase(), promo_id=7)
    assert result["sent"] == 0 and result["errors"]


# ------------------------------------------------------------------ helper
# promo_repo.get / catalog_repo.get_media — асинхронные; для подмены в lambda
# оборачиваем значение в корутину, чтобы вызов `await promo_repo.get(...)` сработал.
async def _submit_coro(value):
    return value


# ------------------------------------------------------------------ товарное промо
def _product_promo(**kw):
    base = dict(
        id=7, code="promo_prod001", text="", cover_media_id=None,
        targets=[], is_active=True,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        product_id=42, sections=["media", "description", "phone", "link"],
        excluded_media_ids=[], description_override="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _product(media=None, description="Гречишный мёд, 100 г"):
    return SimpleNamespace(
        id=42, title="Мёд гречишный", description=description,
        media=media or [],
    )


def _media(mid, kind="photo", tg="tg1", maxtok="mxtok1"):
    return SimpleNamespace(
        id=mid, kind=kind, tg_file_id=tg, max_token=maxtok,
        messenger_mid=None, is_broken=False, variant_id=None, is_poster=False,
    )


def _patch_product_promo(monkeypatch, promo, product, *, phone=""):
    """Подменить promo_repo.get и загрузку товара+настроек для товарного промо."""
    async def _get(session, pid):
        return promo
    monkeypatch.setattr(promo_repo, "get", _get)

    async def _load_product(session, product_id):
        return product
    monkeypatch.setattr(ps, "_load_product", _load_product)

    async def _contact_phone(session):
        return phone
    monkeypatch.setattr(ps, "_contact_phone", _contact_phone)


def test_normalize_sections_default_and_canon():
    # пусто/мусор → все блоки в фиксированном порядке
    assert ps.normalize_sections(None) == ["media", "description", "phone", "link"]
    assert ps.normalize_sections("мусор") == ["media", "description", "phone", "link"]
    # порядок канонический, дубли и неизвестные отбрасываются
    assert ps.normalize_sections(["link", "media", "link", "xyz"]) == ["media", "link"]


async def test_build_product_promo_parts_all_blocks(monkeypatch):
    _enable_both_platforms(monkeypatch)
    promo = _product_promo()
    product = _product(media=[_media(1), _media(2, kind="video")])
    _patch_product_promo(monkeypatch, promo, product, phone="+7 900 111-22-33")

    async with FakeDatabase().session() as session:
        parts = await ps.build_product_promo_parts(
            session, promo, code="promo_prod001",
            link="https://t.me/shop_bot?startapp=promo_prod001",
        )
    assert len(parts["media"]) == 2
    assert "Мёд гречишный" in parts["text"]
    assert "Гречишный мёд, 100 г" in parts["text"]
    assert "+7 900 111-22-33" in parts["text"]
    assert "https://t.me/shop_bot?startapp=promo_prod001" in parts["text"]


async def test_build_product_promo_parts_excluded_and_override(monkeypatch):
    _enable_both_platforms(monkeypatch)
    # одно медиа исключено; описание заменено правкой владелицы
    promo = _product_promo(excluded_media_ids=[2], description_override="Свежий урожай!")
    product = _product(media=[_media(1), _media(2, kind="video")])
    _patch_product_promo(monkeypatch, promo, product, phone="+7 900 111-22-33")

    async with FakeDatabase().session() as session:
        parts = await ps.build_product_promo_parts(
            session, promo, code="promo_prod001", link="https://t.me/b?startapp=x")
    assert len(parts["media"]) == 1          # видео-медиа убрано
    assert "Свежий урожай!" in parts["text"]
    assert "Гречишный мёд" not in parts["text"]   # дефолтное описание не попало


async def test_build_product_promo_parts_phone_block_skipped_when_empty(monkeypatch):
    _enable_both_platforms(monkeypatch)
    promo = _product_promo()
    product = _product(media=[_media(1)])
    _patch_product_promo(monkeypatch, promo, product, phone="")   # телефон не задан

    async with FakeDatabase().session() as session:
        parts = await ps.build_product_promo_parts(session, promo, code="promo_x", link="")
    # телефон и ссылка пропущены (нет данных), описание на месте
    assert "Для связи" not in parts["text"]
    assert "моём магазине" not in parts["text"]
    assert "Мёд гречишный" in parts["text"]


async def test_send_product_promo_to_owner_uses_group(monkeypatch):
    """Товарное промо: send_media_group с медиа товара и подписью из блоков."""
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    promo = _product_promo()
    product = _product(media=[_media(1), _media(2, kind="video")])
    _patch_product_promo(monkeypatch, promo, product, phone="+7 900 111-22-33")

    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    assert ok is True
    await disp.drain()

    tg_api = next(a for a in disp.apis if a.platform == "telegram")
    assert tg_api.group_sent and tg_api.group_sent[0]["chat_id"] == "777"
    assert len(tg_api.group_sent[0]["media"]) == 2
    assert "+7 900 111-22-33" in tg_api.group_sent[0]["caption"]
    max_api = next(a for a in disp.apis if a.platform == "max")
    assert max_api.group_sent and len(max_api.group_sent[0]["media"]) == 2
    ps._ME_CACHE.clear()


async def test_product_promo_max_only_media_rescued_for_telegram(monkeypatch):
    """Медиа только в MAX (нет tg_file_id): TG-отправка доснимает копию через сервер.

    Прод-баг: Telegram не принимает MAX-токены как медиа, send_media_group
    возвращал "" молча — промо не доходило. Теперь _ensure_platform_media
    скачивает байты из MAX и заливает в Telegram, альбом уходит целиком.
    """
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    promo = _product_promo()
    # медиа есть ТОЛЬКО в MAX: tg_file_id=None, max_token заполнен
    product = _product(media=[_media(1, tg=None, maxtok="mxtok-only")])
    _patch_product_promo(monkeypatch, promo, product, phone="")

    async def fake_fetch(ref, client=None, kind="photo"):
        return b"fake-bytes"

    async def fake_mirror_tg(data, filename, kind="photo"):
        return {"tg_file_id": "tg-rescued-1"}

    # promo.py импортирует хелперы лениво (внутри _ensure_platform_media) —
    # подменяем саму функцию в модуле promo, чтобы подмена сработала.
    monkeypatch.setattr(ps, "_ensure_platform_media", _ensure_with_fakes(fake_fetch, fake_mirror_tg))

    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    assert ok is True
    await disp.drain()

    tg_api = next(a for a in disp.apis if a.platform == "telegram")
    # TG-альбом ушёл с доснятой копией (tg_file_id заполнен)
    assert tg_api.group_sent and len(tg_api.group_sent[0]["media"]) == 1
    ref = tg_api.group_sent[0]["media"][0]
    assert ref.tg_file_id == "tg-rescued-1"
    # текст вместо фото НЕ отправлен
    assert tg_api.sent == []
    ps._ME_CACHE.clear()


def _ensure_with_fakes(fake_fetch, fake_mirror_tg):
    """Заменить _ensure_platform_media на версию с подменёнными хелперами.

    Нужна потому, что promo.py импортирует _fetch_media_bytes/_mirror_to_tg
    лениво внутри функции: monkeypatch модуля upload не виден при ленивом
    импорте. Подменяем саму функцию в модуле promo.
    """
    from shop.messengers.base import MediaRef

    async def _ensure(media, platform):
        out = []
        for r in media:
            if platform == "telegram" and not r.tg_file_id and r.max_token:
                try:
                    data = await fake_fetch(r, None, kind=r.kind)
                except Exception:
                    data = None
                if data:
                    mirrored = await fake_mirror_tg(data, "x", r.kind)
                    if mirrored and mirrored.get("tg_file_id"):
                        out.append(MediaRef(
                            kind=r.kind, tg_file_id=mirrored["tg_file_id"],
                            max_token=r.max_token, messenger_mid=r.messenger_mid,
                        ))
                        continue
            out.append(r)
        return out

    return _ensure


async def test_product_promo_no_media_at_all_not_sent(monkeypatch):
    """У товара вообще нет медиа: промо БЕЗ фото НЕ отправляется.

    Отправка не подменяет фото текстом — медиа нет, сообщение не уходит.
    (Проверка «есть ли медиа» выполнена при создании промо.)
    """
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    promo = _product_promo()
    product = _product(media=[])
    _patch_product_promo(monkeypatch, promo, product, phone="+7 900 111-22-33")

    disp = FakeDispatcher()
    ok = await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    assert ok is True   # задачи поставлены, но отправка не удалась
    await disp.drain()

    for api in disp.apis:
        assert api.group_sent == []
        assert api.sent == []   # ни текста, ни фото — промо без медиа не уходит
    ps._ME_CACHE.clear()


async def test_product_promo_tg_copy_failure_still_no_text(monkeypatch):
    """Досбор TG-копии упал: медиа пропускается, текст вместо фото НЕ шлётся."""
    _enable_both_platforms(monkeypatch)
    ps._ME_CACHE.clear()
    promo = _product_promo()
    product = _product(media=[_media(1, tg=None, maxtok="mxtok-only")])
    _patch_product_promo(monkeypatch, promo, product, phone="")

    async def failing_fetch(ref, client=None, kind="photo"):
        raise RuntimeError("MAX недоступен")

    async def failing_mirror(data, filename, kind="photo"):
        return None

    monkeypatch.setattr(
        ps, "_ensure_platform_media", _ensure_with_fakes(failing_fetch, failing_mirror)
    )

    disp = FakeDispatcher()
    await ps.send_promo_to_owner(disp, FakeDatabase(), promo_id=7)
    await disp.drain()

    tg_api = next(a for a in disp.apis if a.platform == "telegram")
    assert tg_api.group_sent == []
    assert tg_api.sent == []   # текст вместо фото не отправляется
    ps._ME_CACHE.clear()


# ------------------------------------------------------------------ promo_has_media
async def test_promo_has_media_product_with_gallery(monkeypatch):
    """Товарное промо: в галерее есть unintegrated медиа → True."""
    product = _product(media=[_media(1), _media(2, kind="video")])

    async def _load(session, pid):
        return product
    monkeypatch.setattr(ps, "_load_product", _load)
    promo = _product_promo()
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is True


async def test_promo_has_media_product_empty_gallery(monkeypatch):
    """Товарное промо: галерея пуста → False."""
    product = _product(media=[])

    async def _load(session, pid):
        return product
    monkeypatch.setattr(ps, "_load_product", _load)
    promo = _product_promo()
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is False


async def test_promo_has_media_product_all_excluded(monkeypatch):
    """Товарное промо: все медиа исключены → False."""
    product = _product(media=[_media(1)])

    async def _load(session, pid):
        return product
    monkeypatch.setattr(ps, "_load_product", _load)
    promo = _product_promo(excluded_media_ids=[1])
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is False


async def test_promo_has_media_classic_with_cover(monkeypatch):
    """Классическое промо: обложка есть и не битая → True."""
    cover = SimpleNamespace(id=42, is_broken=False, kind="photo")

    async def _get_media(session, mid):
        return cover
    monkeypatch.setattr(catalog_repo, "get_media", _get_media)
    promo = _promo(cover=42)
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is True


async def test_promo_has_media_classic_no_cover(monkeypatch):
    """Классическое промо: обложки нет → False."""
    promo = _promo(cover=None)
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is False


async def test_promo_has_media_classic_broken_cover(monkeypatch):
    """Классическое промо: обложка битая → False."""
    cover = SimpleNamespace(id=42, is_broken=True, kind="photo")

    async def _get_media(session, mid):
        return cover
    monkeypatch.setattr(catalog_repo, "get_media", _get_media)
    promo = _promo(cover=42)
    async with FakeDatabase().session() as session:
        assert await ps.promo_has_media(session, promo) is False
