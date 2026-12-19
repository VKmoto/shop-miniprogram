"""Unit-тесты owner-эндпоинтов «Промо» на ФЕЙКОВОМ aiohttp-приложении (без сети/PG).

Собираем минимальное web.Application с errorhandler-middleware и подменяем:
- promo_handlers._require_owner → всегда «владелица» (роль проверяется отдельно);
- functions shop.db.promo_repo.* → in-memory хранилище (CRUD без БД);
- catalog_repo.get_media → None (обложек нет);
- app[DISPATCHER_KEY] → FakeDispatcher (записывает submit_notify).

Так проверяем разбор тела/валидацию/статусы/сериализацию — то, что делает
тонкий API-слой, — не трогая Postgres и сеть. Интеграцию с реальной БД покрывает
test_promo_repo.py (skipif без TEST_DATABASE_URL).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from shop import config
from shop.api import promo_handlers as ph
from shop.api import handlers as H
from shop.api.dispatcher import DISPATCHER_KEY
from shop.db import catalog_repo
from shop.db import promo_repo as repo
from shop.db.models import PromoMessage  # для isinstance-совместимости полей


# ------------------------------------------------------------------ in-memory хранилище
class Store:
    def __init__(self):
        self.rows: dict[int, SimpleNamespace] = {}
        self.next_id = 1

    def add(self, *, code, text, cover_media_id=None, targets=None, is_active=True,
            product_id=None, sections=None, excluded_media_ids=None,
            description_override=""):
        obj = SimpleNamespace(
            id=self.next_id, code=code, text=text, cover_media_id=cover_media_id,
            targets=list(targets or []), is_active=is_active,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            # товарное промо (миграция 0020_promo_product)
            product_id=product_id,
            sections=list(sections or []),
            excluded_media_ids=list(excluded_media_ids or []),
            description_override=description_override,
        )
        self.rows[self.next_id] = obj
        self.next_id += 1
        return obj

    def by_code(self, code):
        for o in self.rows.values():
            if o.code == code:
                return o
        return None


@pytest.fixture
def store():
    return Store()


class FakeDispatcher:
    def __init__(self):
        self.calls: list[tuple[str, object]] = []

    def submit_notify(self, platform, fn):
        self.calls.append((platform, fn))
        return True


@pytest.fixture
def dispatcher():
    return FakeDispatcher()


def _patch_repo(monkeypatch, store):
    """Подменить CRUD promo_repo на in-memory (асинхронные обёртки)."""
    async def _list_all(session, *, only_active=False):
        rows = list(store.rows.values())
        if only_active:
            rows = [r for r in rows if r.is_active]
        return sorted(rows, key=lambda r: r.id, reverse=True)

    async def _get(session, pid):
        return store.rows.get(pid)

    async def _get_by_code(session, code):
        return store.by_code(code) if code else None

    async def _create(session, *, code, text, cover_media_id=None, targets=None,
                      is_active=True, product_id=None, sections=None,
                      excluded_media_ids=None, description_override=""):
        return store.add(code=code, text=text, cover_media_id=cover_media_id,
                         targets=targets, is_active=is_active,
                         product_id=product_id, sections=sections,
                         excluded_media_ids=excluded_media_ids,
                         description_override=description_override)

    async def _update(session, pid, **fields):
        o = store.rows.get(pid)
        if o is None:
            return False
        for k, v in fields.items():
            setattr(o, k, v)
        return True

    async def _set_targets(session, pid, targets):
        o = store.rows.get(pid)
        if o is None:
            return False
        o.targets = list(targets or [])
        return True

    async def _delete(session, pid):
        return store.rows.pop(pid, None) is not None

    async def _cover_used_by_other(session, cover_media_id, *, exclude_id=None):
        for oid, o in store.rows.items():
            if oid != exclude_id and o.cover_media_id == cover_media_id:
                return True
        return False

    monkeypatch.setattr(repo, "list_all", _list_all)
    monkeypatch.setattr(repo, "get", _get)
    monkeypatch.setattr(repo, "get_by_code", _get_by_code)
    monkeypatch.setattr(repo, "create", _create)
    monkeypatch.setattr(repo, "update", _update)
    monkeypatch.setattr(repo, "set_targets", _set_targets)
    monkeypatch.setattr(repo, "delete", _delete)
    monkeypatch.setattr(repo, "cover_used_by_other", _cover_used_by_other)


class FakeDatabase:
    def session(self):
        @asynccontextmanager
        async def _cm():
            yield SimpleNamespace()
        return _cm()


@pytest.fixture
def app(monkeypatch, store, dispatcher):
    _patch_repo(monkeypatch, store)
    monkeypatch.setattr(catalog_repo, "get_media", lambda session, mid: _none_coro())
    # В conftest TELEGRAM_OWNER_ID=0 и MAX_BOT_TOKEN="" → обе платформы «выключены»;
    # для «Отправить мне»/«Опубликовать» включаем хотя бы одну (отправка фейковая).
    monkeypatch.setattr(config, "TELEGRAM_OWNER_ID", 777, raising=False)

    # «владелица» по умолчанию
    authed = SimpleNamespace(role="owner")

    async def _owner(request):
        return authed
    monkeypatch.setattr(ph, "_require_owner", _owner)

    application = web.Application(middlewares=[H.api_middleware_errorhandler_factory()])
    application[DISPATCHER_KEY] = dispatcher
    application[H.DB_KEY] = FakeDatabase()
    # Товар для проверки «товарное промо»: get_product → простая строка.
    async def _get_product(session, pid, *, with_media=True):
        return SimpleNamespace(id=pid, title="Мёд", description="Гречишный")
    monkeypatch.setattr(catalog_repo, "get_product", _get_product)
    # Проверка «есть ли медиа» в promo_handlers — отдельная логика (юнит-тесты
    # promo_has_media ниже). В CRUD-тестах не мешаем: подменяем на always-True,
    # чтобы фикстура не требовала реальных медиа в фейковой сессии.
    async def _has_media_true(session, promo):
        return True
    monkeypatch.setattr(ph.promo_svc, "promo_has_media", _has_media_true)
    ph.setup_promo_routes(application)
    return application


async def _none_coro():
    return None


@pytest.fixture
async def client(app):
    async with TestClient(TestServer(app)) as c:
        yield c


# ------------------------------------------------------------------ CRUD через HTTP
async def test_create_then_list(client, store):
    r = await client.post("/api/owner/promo", json={"text": "Мёд к чаю!"})
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["text"] == "Мёд к чаю!"
    assert body["code"].startswith("promo_")
    assert body["is_active"] is True

    r = await client.get("/api/owner/promo")
    assert r.status == 200
    items = (await r.json())["promo"]
    assert any(p["id"] == body["id"] for p in items)


async def test_create_requires_text(client):
    r = await client.post("/api/owner/promo", json={"text": "   "})
    assert r.status == 400
    assert (await r.json())["error"]["code"] == "bad_request"


async def test_create_with_custom_code_and_targets(client):
    r = await client.post("/api/owner/promo", json={
        "text": "Летняя акция", "code": "summer",
        "targets": [{"platform": "MAX", "chat_id": "c1", "pinned": False},
                    {"platform": "max", "chat_id": ""}],   # пустой chat_id — отфильтруется
    })
    assert r.status == 200
    body = await r.json()
    assert body["code"] == "promo_summer"          # префикс добавлен
    assert len(body["targets"]) == 1
    t = body["targets"][0]
    assert t["platform"] == "max" and t["chat_id"] == "c1" and t["pinned"] is False


async def test_create_dedups_code(client, store):
    store.add(code="promo_taken", text="занятый")
    r = await client.post("/api/owner/promo", json={"text": "новый", "code": "taken"})
    assert r.status == 200
    body = await r.json()
    assert body["code"] != "promo_taken"            # догенерирован
    assert body["code"].startswith("promo_")


async def test_update_text_and_active(client, store):
    r = await client.post("/api/owner/promo", json={"text": "старый"})
    pid = (await r.json())["id"]
    r = await client.patch(f"/api/owner/promo/{pid}",
                           json={"text": "новый", "is_active": False})
    assert r.status == 200
    body = await r.json()
    assert body["text"] == "новый" and body["is_active"] is False


async def test_update_empty_text_400(client, store):
    r = await client.post("/api/owner/promo", json={"text": "x"})
    pid = (await r.json())["id"]
    r = await client.patch(f"/api/owner/promo/{pid}", json={"text": "  "})
    assert r.status == 400


async def test_update_not_found(client):
    r = await client.patch("/api/owner/promo/999999", json={"text": "x"})
    assert r.status == 404


async def test_delete(client):
    r = await client.post("/api/owner/promo", json={"text": "удалить"})
    pid = (await r.json())["id"]
    r = await client.delete(f"/api/owner/promo/{pid}")
    assert r.status == 200
    r = await client.delete(f"/api/owner/promo/{pid}")
    assert r.status == 404


# ------------------------------------------------------------------ targets
async def test_set_targets(client):
    r = await client.post("/api/owner/promo", json={"text": "t"})
    pid = (await r.json())["id"]
    r = await client.put(f"/api/owner/promo/{pid}/targets", json={
        "targets": [{"platform": "max", "chat_id": "c1", "pinned": True},
                    {"platform": "max", "chat_id": "c2"}],
    })
    assert r.status == 200
    body = await r.json()
    assert [t["chat_id"] for t in body["targets"]] == ["c1", "c2"]
    assert body["targets"][1]["pinned"] is True    # дефолт pinned=True


async def test_set_targets_accepts_bare_list(client):
    r = await client.post("/api/owner/promo", json={"text": "t"})
    pid = (await r.json())["id"]
    r = await client.put(f"/api/owner/promo/{pid}/targets",
                         json=[{"platform": "max", "chat_id": "solo"}])
    assert r.status == 200
    body = await r.json()
    assert [t["chat_id"] for t in body["targets"]] == ["solo"]


async def test_set_targets_not_found(client):
    r = await client.put("/api/owner/promo/999999/targets", json={"targets": []})
    assert r.status == 404


# ------------------------------------------------------------------ send-me / publish
async def test_send_me_uses_dispatcher(client, dispatcher):
    r = await client.post("/api/owner/promo", json={"text": "t"})
    pid = (await r.json())["id"]
    r = await client.post(f"/api/owner/promo/{pid}/send-me")
    assert r.status == 200
    body = await r.json()
    assert body["ok"] is True and body["delivered"] is True
    # диспетчер получил заявки (платформы зависят от env; в conftest MAX пусто → tg)
    assert dispatcher.calls


async def test_send_me_no_media_warns(client, store, monkeypatch):
    """Промо без медиа: «Отправить мне» отказывает с понятным напоминанием."""
    # Создаём промо при always-True (фикстура), потом подменяем на False
    # только для проверки send_me.
    r = await client.post("/api/owner/promo", json={"text": "t"})
    assert r.status == 200, await r.text()
    pid = (await r.json())["id"]

    async def _has_media_false(session, promo):
        return False
    monkeypatch.setattr(ph.promo_svc, "promo_has_media", _has_media_false)

    r = await client.post(f"/api/owner/promo/{pid}/send-me")
    assert r.status == 400
    body = await r.json()
    assert body["error"]["code"] == "no_media"
    assert "медиа" in body["error"]["message"]


async def test_send_me_not_found(client):
    r = await client.post("/api/owner/promo/999999/send-me")
    assert r.status == 404


async def test_publish_sumsmarizes(client, dispatcher):
    r = await client.post("/api/owner/promo", json={
        "text": "t",
        "targets": [{"platform": "max", "chat_id": "c1", "pinned": True},
                    {"platform": "max", "chat_id": "c2", "pinned": False}],
    })
    pid = (await r.json())["id"]
    r = await client.post(f"/api/owner/promo/{pid}/publish")
    assert r.status == 200
    body = await r.json()
    assert body["ok"] is True
    assert body["sent"] == 2 and body["pinned"] == 1
    assert [p for p, _ in dispatcher.calls] == ["max", "max"]


async def test_publish_not_found(client):
    r = await client.post("/api/owner/promo/999999/publish")
    assert r.status == 404


# ------------------------------------------------------------------ доступ (роль)
async def test_non_owner_forbidden(app, store, dispatcher, monkeypatch):
    # Пересобираем клиент, где _require_owner бросает _Forbidden → middleware отдаст 403.
    async def _deny(request):
        raise H._Forbidden()
    monkeypatch.setattr(ph, "_require_owner", _deny)
    async with TestClient(TestServer(app)) as c:
        r = await c.get("/api/owner/promo")
        assert r.status == 403
        assert (await r.json())["error"]["code"] == "forbidden"


# ------------------------------------------------------------------ сериализация (чистая)
def test_serialize_promo_shape():
    p = SimpleNamespace(id=3, code="promo_x", text="t", cover_media_id=9,
                        targets=[{"platform": "max", "chat_id": "c"}],
                        is_active=True,
                        created_at=datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc),
                        product_id=None, sections=None, excluded_media_ids=None,
                        description_override="")
    d = ph.serialize_promo(p)
    assert d["id"] == "3" and d["cover_media_id"] == "9"
    assert d["is_active"] is True
    assert d["created_at"].startswith("2026-01-02")


def test_serialize_promo_none_cover():
    p = SimpleNamespace(id=1, code="promo_a", text="", cover_media_id=None,
                        targets=None, is_active=False, created_at=None,
                        product_id=None, sections=None, excluded_media_ids=None,
                        description_override="")
    d = ph.serialize_promo(p)
    assert d["cover_media_id"] is None and d["targets"] == []
    assert d["created_at"] == "" and d["is_active"] is False


# ------------------------------------------------------------------ обложка (загрузка + очистка)
def _multipart_image(filename="cover.jpg"):
    """multipart/form-data с одним файлом-«фото» (aiohttp.FormData для TestClient)."""
    from aiohttp import FormData

    form = FormData()
    form.add_field("file", b"\xff\xd8\xff" + b"\x00" * 64,
                   filename=filename, content_type="image/jpeg")
    return form


def _patch_get_media_orphan(monkeypatch):
    """get_media → строка-обложка (product_id=None): тогда очистка реально срабатывает."""
    async def _get_media(session, mid):
        return SimpleNamespace(id=mid, product_id=None, kind="photo", is_broken=False)
    monkeypatch.setattr(catalog_repo, "get_media", _get_media)


async def test_promo_upload_cover_sets_cover_and_returns(client, store, monkeypatch):
    """POST /promo/{id}/cover: загрузили обложку → промо получил cover_media_id."""
    r = await client.post("/api/owner/promo", json={"text": "Мёд"})
    pid = (await r.json())["id"]
    # save_promo_cover → новая строка product_media id=500 (без сети).
    async def _fake_save(database, *, data, filename, **kw):
        return {"id": 500, "product_id": None, "kind": "photo",
                "sort_order": 0, "tg_file_id": "t", "max_token": None}
    monkeypatch.setattr("shop.media.upload.save_promo_cover", _fake_save)

    r = await client.post(f"/api/owner/promo/{pid}/cover", data=_multipart_image())
    assert r.status == 200
    assert (await r.json())["cover_media_id"] == "500"


async def test_promo_upload_cover_not_found(client):
    r = await client.post("/api/owner/promo/999999/cover", data=_multipart_image())
    assert r.status == 404


async def test_promo_delete_removes_orphan_cover(client, store, monkeypatch):
    """Удаление промо с обложкой-промо → старая строка медиа удалена (осиротела)."""
    _patch_get_media_orphan(monkeypatch)
    deleted: list[int] = []

    async def _fake_delete_media(session, media_id):
        deleted.append(media_id)
        return True
    monkeypatch.setattr(ph.media_repo, "delete_media", _fake_delete_media)

    r = await client.post("/api/owner/promo", json={"text": "t", "cover_media_id": 42})
    pid = (await r.json())["id"]
    r = await client.delete(f"/api/owner/promo/{pid}")
    assert r.status == 200
    assert deleted == [42]   # обложка убрана


async def test_promo_update_new_cover_deletes_old(client, store, monkeypatch):
    """Смена обложки → старая осиротевшая строка удалена, новая осталась."""
    _patch_get_media_orphan(monkeypatch)
    deleted: list[int] = []

    async def _fake_delete_media(session, media_id):
        deleted.append(media_id)
        return True
    monkeypatch.setattr(ph.media_repo, "delete_media", _fake_delete_media)

    r = await client.post("/api/owner/promo", json={"text": "t", "cover_media_id": 42})
    pid = (await r.json())["id"]
    r = await client.patch(f"/api/owner/promo/{pid}", json={"cover_media_id": 43})
    assert r.status == 200
    assert (await r.json())["cover_media_id"] == "43"
    assert deleted == [42]   # старая обложка убрана
