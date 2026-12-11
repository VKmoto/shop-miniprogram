"""Раздача мини-аппа: /app отдаёт SPA, /assets — только белые списки файлов.

Тесты НЕ зависят от реального dist/ (его может ещё не быть в дереве до
сборки на GitHub Actions) — подкладываем фиктивный бандл в tmp_path и
подменяем static_app.DIST_DIR.
"""
from __future__ import annotations

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from shop.api import static_app

_FAKE_INDEX = '<!doctype html><div id="root"></div><script src="./assets/index-abc.js"></script>'


@pytest.fixture
def dist(tmp_path, monkeypatch):
    """Фиктивный собранный бандл: index.html + assets/index-abc.js."""
    (tmp_path / "assets").mkdir(parents=True)
    (tmp_path / "index.html").write_text(_FAKE_INDEX, encoding="utf-8")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setattr(static_app, "DIST_DIR", tmp_path)
    return tmp_path


def _app() -> web.Application:
    app = web.Application()
    static_app.setup_miniapp_routes(app)
    return app


async def test_app_index_returns_html(dist):
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/app")
        assert r.status == 200
        assert r.headers["Content-Type"].startswith("text/html")
        assert 'id="root"' in await r.text()


async def test_app_deep_link_serves_index(dist):
    """Deep-link /app?startapp=… и любые пути внутри /app — тоже SPA."""
    async with TestClient(TestServer(_app())) as c:
        for url in ("/app/", "/app/?startapp=chat-9", "/app/orders/5"):
            r = await c.get(url)
            assert r.status == 200, url
            assert r.headers["Content-Type"].startswith("text/html")


async def test_app_no_slash_rewrites_asset_links(dist):
    """/app (без слэша) — ссылки ./assets/… переписываются в ./app/assets/…,
    чтобы браузер не резолвил их как /assets/… вне /app."""
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/app")
        assert r.status == 200
        html = await r.text()
        assert "./app/assets/" in html
        assert "./assets/" not in html


async def test_asset_links_get_build_stamp(dist):
    """Ссылки на ассеты получают ?v=<штамп сборки> — при пересборке ссылка
    меняется, и закэшированный браузером старый ответ обходится автоматически."""
    (dist / "assets" / "index-abc.css").write_text("body{}", encoding="utf-8")
    (dist / "index.html").write_text(
        '<!doctype html><div id="root"></div>'
        '<script type="module" src="./assets/index-abc.js"></script>'
        '<link rel="stylesheet" href="./assets/index-abc.css">',
        encoding="utf-8",
    )
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/app/")
        assert r.status == 200
        html = await r.text()
        import re
        assert re.search(r'\./assets/index-[A-Za-z0-9_-]+\.js\?v=[0-9a-f]{12}', html)
        assert re.search(r'\./assets/index-[A-Za-z0-9_-]+\.css\?v=[0-9a-f]{12}', html)


async def test_stamped_asset_url_served(dist):
    """URL с ?v=… сервер отдаёт как обычный ассет (query не ломает раздачу)."""
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/app/assets/index-abc.js?v=deadbeef1234")
        assert r.status == 200
        assert r.headers["Content-Type"] == "text/javascript"


async def test_assets_serves_bundle_file(dist):
    js = dist / "assets" / "index-abc.js"
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/assets/index-abc.js")
        assert r.status == 200
        body = await r.read()
        # ассеты отдаются со сжатием, но клиент aiohttp распаковывает сам —
        # поэтому проверяем и «как есть», и распакованное
        if r.headers.get("Content-Encoding") == "gzip":
            import gzip

            try:
                body = gzip.decompress(body)
            except gzip.BadGzipFile:
                pass  # уже распаковано клиентом
        assert len(body) == js.stat().st_size
        # имя файла содержит хэш сборки → он неизменяем, кэшируем надолго
        cache = r.headers["Cache-Control"]
        assert "immutable" in cache and "max-age=31536000" in cache
        # тот же файл доступен и по /app/assets/… (слайш-вариант index.html)
        r2 = await c.get("/app/assets/index-abc.js")
        assert r2.status == 200


async def test_assets_content_type_is_browser_safe(dist):
    """Content-Type критичен: <script type="module"> не выполнится с
    application/octet-stream → белый экран мини-аппа в Telegram/MAX."""
    (dist / "assets" / "style-abc.css").write_text("body{}", encoding="utf-8")
    async with TestClient(TestServer(_app())) as c:
        js = await c.get("/app/assets/index-abc.js")
        css = await c.get("/app/assets/style-abc.css")
        assert js.status == 200
        assert js.headers["Content-Type"] == "text/javascript"
        assert css.status == 200
        assert css.headers["Content-Type"] == "text/css"


async def test_assets_unknown_and_bad_extension_rejected(dist):
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/assets/main.py")            # расширение не из белого списка
        assert r.status == 404
        r = await c.get("/assets/missing-abc123.js")  # файла нет
        assert r.status == 404
        r = await c.get("/assets/%2e%2e%2fsecret.txt")  # точка-точка в имени
        assert r.status == 404


async def test_assets_no_path_traversal(dist):
    """Нельзя вытащить файл за пределы assets/ (имя фильтруется + is_relative_to)."""
    (dist / "secret.txt").write_text("top-secret", encoding="utf-8")
    async with TestClient(TestServer(_app())) as c:
        # прямое имя с «..» не проходит regex; закодированное канонизируется aiohttp
        r = await c.get("/assets/..%2Fsecret.txt")
        assert r.status == 404


async def test_web_index_uses_base_prefix(dist):
    """Браузерная версия /web: ссылки должны резолвиться в /web/assets/… .

    Регресс, пойманный в проде: при переписывании ./assets → ./web/assets
    на странице /web/ получался /web/web/assets/… и приложение не грузилось.
    Теперь префикс задаётся <base href="/web/">, сами ссылки не трогаем.
    """
    async with TestClient(TestServer(_app())) as c:
        for url in ("/web", "/web/", "/web/orders/5"):
            r = await c.get(url)
            assert r.status == 200, url
            html = await r.text()
            assert '<base href="/web/">' in html, url
            assert "./web/assets/" not in html, url      # никакого двойного префикса
            assert "./assets/index-abc.js?v=" in html, url


async def test_web_assets_served(dist):
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/web/assets/index-abc.js")
        assert r.status == 200
        assert r.headers["Content-Type"] == "text/javascript"


async def test_missing_dist_degrades_to_503(tmp_path, monkeypatch):
    """Если dist удалён из repo — понятный 503 вместо падения приложения."""
    monkeypatch.setattr(static_app, "DIST_DIR", tmp_path)  # пустая папка без index.html
    async with TestClient(TestServer(_app())) as c:
        r = await c.get("/app")
        assert r.status == 503
