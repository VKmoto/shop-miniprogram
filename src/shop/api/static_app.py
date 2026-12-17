"""Раздача статики мини-аппа (React SPA) из aiohttp.

Бандл собирается vite в src/shop/web/miniapp/dist и КОММИТИТСЯ в репозиторий:
Amvera крутит python-toolchain и npm не запускает, поэтому в контейнер попадает
только то, что лежит в git (см. ARCHITECTURE §10, «один контейнер»).

Маршруты:
- GET /app            — index.html (стартовая страница мини-аппа);
- GET /assets/...     — js/css бандла (именованные файлы vite, кэшируются жёстко);
- остальные /app/...  — index.html: роутер мини-аппа хешевый, но deep-link
  «/app?startapp=…» и любой мусор внутри /app должны отдавать страницу, а не 404.

Если dist не найден (например, кто-то удалил из repo), приложение НЕ падает:
/app отдаёт 503 с понятной строкой — это видно в логе и в браузере.
"""
from __future__ import annotations

import gzip
import logging
import re
from pathlib import Path
from typing import Optional

from aiohttp import web

# Кэш палитр: палитра магазина читается из БД при отдаче index.html и встраивается
# в <html data-palette="..."> ДО первой отрисовки (иначе «мелькание» старого цвета
# при смене палитры). Кэш на 30 секунд: палитра меняется редко, а каждый запрос к
# /app не должен ходить в БД.
_PALETTE_CACHE: dict[str, tuple[str, float]] = {}  # slug -> (palette, ts)
_PALETTE_TTL_S = 30.0


def invalidate_palette_cache() -> None:
    """Сбросить кэш палитр (вызывается после смены палитры владельцем)."""
    _PALETTE_CACHE.clear()


# Кэш сжатых ассетов: имя файла содержит хэш сборки, содержимое не меняется.
_gzip_cache: dict[str, bytes] = {}


def _gzip_cached(path: Path) -> bytes:
    key = path.name
    cached = _gzip_cache.get(key)
    if cached is not None:
        return cached
    packed = gzip.compress(path.read_bytes(), compresslevel=6)
    if len(_gzip_cache) < 64:
        _gzip_cache[key] = packed
    return packed

logger = logging.getLogger("shop.api")

# Валидные палитры (дублируем из handlers.py, чтобы не тянуть его импорт сюда).
VALID_PALETTES = {"warm", "lavender", "rose", "silver", "mint"}
DEFAULT_PALETTE = "warm"


async def _get_shop_palette(request: web.Request) -> str:
    """Палитра магазина для index.html: из БД, с кэшем на 30 секунд.

    В мультитенантном режиме request.app[DB_KEY] — TenantDatabaseRouter, который
    сам выбирает БД активного магазина по tenant-контексту. Вне рантайма — legacy-БД.
    """
    import time

    from shop.tenant_runtime import current_tenant

    ctx = current_tenant()
    slug = ctx.slug if ctx is not None else "__legacy__"
    now = time.monotonic()
    cached = _PALETTE_CACHE.get(slug)
    if cached is not None and now - cached[1] < _PALETTE_TTL_S:
        return cached[0]

    palette = DEFAULT_PALETTE
    try:
        # КЛЮЧ AppKey("db"), а не строка "db": app хранит данные по объектах
        # AppKey, и строковый доступ дал бы KeyError (проглоченный except'ом →
        # палитра всегда дефолтная, выбор владелицы терялся при перезагрузке).
        from shop.api.handlers import DB_KEY

        database = request.app[DB_KEY]
        from shop.db.models import Setting

        async with database.session() as session:
            s = await session.get(Setting, "settings")
            val = (s.value if s else {}) or {}
            pal = str(val.get("palette") or "").strip().lower()
            if pal in VALID_PALETTES:
                palette = pal
    except Exception:  # noqa: BLE001
        # БД недоступна — отдаём дефолтную палитру, страница всё равно загрузится.
        logger.exception("палитра магазина: не удалось прочитать из БД")

    _PALETTE_CACHE[slug] = (palette, now)
    return palette


def _inject_palette(html: str, palette: str) -> str:
    """Встраивает data-palette в <html> до первой отрисовки (без «мелькания»)."""
    if palette == DEFAULT_PALETTE:
        return html  # дефолт — ничего не меняем, CSS и так тёплый
    return html.replace("<html lang=", f'<html data-palette="{palette}" lang=', 1)

# безопасное имя ассета: только файлы vite (хэшированные имена), без слэшей
_SAFE_ASSET = re.compile(r"[A-Za-z0-9._-]{1,200}")

# расширения, которые отдаём из dist/assets
_ALLOWED_EXT = {".js", ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".woff",
                ".woff2", ".ico", ".webmanifest", ".json"}

# MIME-типы по расширению. КРИТИЧНО: <script type="module"> браузер выполняет
# только с JavaScript-типом; application/octet-stream (дефолт aiohttp для
# неизвестного расширения) = белый экран. Аналогично CSS должен быть text/css.
_ASSET_MIME = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}

# src/shop/api/static_app.py -> src/shop/web/miniapp/dist
DIST_DIR = Path(__file__).resolve().parents[1] / "web" / "miniapp" / "dist"

# Кэш ассетов — умеренный. Приложение на стадии тестирования и пересобирается
# часто: долгий кэш (immutable/год) опасен — любая ошибка сервера (например
# неверный Content-Type) залипает в браузере навсегда. Теперь: клиент хранит
# файл минуту, потом каждый раз перепроверяет у сервера. Плюс ссылки несут
# ?v=<штамп сборки>, так что после пересборки браузер и так ходит по новым URL.
# Имена ассетов содержат хэш сборки (index-WRPxEFeq.js), поэтому файл с таким
# именем НИКОГДА не меняется: держим его в браузере год. Раньше стояло 60 секунд
# с must-revalidate — и каждый заход заново проверял 600 КБ JS, из-за чего первая
# загрузка ощущалась медленной даже с «кэшем».
_ASSET_CACHE = "public, max-age=31536000, immutable"
# index.html — ТОЧКА ВХОДА: имя файла одно и то же, а ссылки внутри ведут на
# assets с новыми хэшами после каждой пересборки. Кэшировать его нельзя НИКАК:
# вебвью Telegram/MAX кэширует agressивно, и старый index ссылается на удалённые
# ассеты → белый экран. no-store + no-transform запрещают кэш и подмену контента.
_HTML_CACHE = "no-store, no-cache, max-age=0, must-revalidate, no-transform"


def _index_response(*, status: int = 200, base: str = "", palette: str = DEFAULT_PALETTE) -> web.Response:
    """index.html; base — префикс, в котором живёт приложение ("" для корня, "web")."""
    index = DIST_DIR / "index.html"
    if not index.is_file():
        logger.error("мини-апп: не найден %s — соберите бандл (vite build) и закоммитьте dist/", index)
        return web.Response(
            status=503, content_type="text/plain", charset="utf-8",
            text="Мини-апп не собран: отсутствует dist/index.html.",
        )
    body = index.read_bytes()
    # «штамп сборки» = SHA-256 index.html. Добавляем его как query ?v=… к ссылкам
    # на ассеты: при каждой пересборке ссылка меняется, и закэшированный в браузере
    # старый ответ (например с неправильным MIME) автоматически обходится — старый
    # URL просто перестаёт использоваться.
    import hashlib
    stamp = hashlib.sha256(body).hexdigest()[:12]
    text = body.decode("utf-8")
    # Палитра магазина встраивается в <html> ДО первой отрисовки: иначе при смене
    # палитры человек видит «мелькание» старого цвета, пока JS не применит новый.
    text = _inject_palette(text, palette)
    if base:
        # Приложение живёт по своему префиксу (/web/). Относительные ссылки
        # (./assets/…) разрешаем через <base>: иначе для /web/ они стали бы
        # /web/web/assets/… (двойной префикс), а для /web без слэша — /assets/…
        base_tag = f'<base href="/{base}/">'
        text, replaced = re.subn(r"<head([^>]*)>", rf"<head\1>{base_tag}", text, count=1)
        if not replaced:      # минимальный HTML без <head> — ставим тег в начало
            text = base_tag + text
    # штамп добавляем к ссылкам на ассеты
    text = re.sub(r'(\./(?:app/|web/)?assets/[^"\']*?)(?=")', r"\1?v=" + stamp, text)
    return web.Response(
        status=status, body=text.encode("utf-8"),
        content_type="text/html", charset="utf-8",
        headers={"Cache-Control": _HTML_CACHE},
    )


def _index_response_rewritten(*, palette: str = DEFAULT_PALETTE) -> web.Response:
    """/app (БЕЗ завершающего слэша): переписываем ссылки ./assets → ./app/assets.

    Без этого браузер открывает /app и резолвит ./assets/… как /assets/… —
    то есть вне /app, что ломает deep-link с кнопки бота (там URL /app без слэша).
    """
    index = DIST_DIR / "index.html"
    if not index.is_file():
        return _index_response(status=503, palette=palette)
    html = index.read_text(encoding="utf-8")
    # ./assets → ./app/assets (все ссылки внутри /app)
    html = html.replace('./assets/', './app/assets/')
    html = _inject_palette(html, palette)
    return web.Response(
        status=200, body=html.encode("utf-8"),
        content_type="text/html", charset="utf-8",
        headers={"Cache-Control": _HTML_CACHE},
    )


async def handle_app_index(request: web.Request) -> web.Response:
    """/app/ (со слэшем) — обычный index; /app (без слэша) — переписанный."""
    palette = await _get_shop_palette(request)
    # если путь заканчивается на слэш — отдаём как есть (ссылки ./assets резолвятся в /app/assets)
    if request.path.endswith("/"):
        return _index_response(palette=palette)
    # иначе (чистый /app) — переписываем ссылки, чтобы они вели внутрь /app
    return _index_response_rewritten(palette=palette)


async def handle_web_index(request: web.Request) -> web.Response:
    """Браузерная версия магазина: тот же мини-апп по адресу /web (со слэшем или без).

    Внутри мессенджера приложение живёт на /app, а в обычном браузере — на /web:
    так у входа по Telegram Login Widget свой адрес, и видно, каким путём пришёл
    человек (в логах и статистике).
    """
    palette = await _get_shop_palette(request)
    return _index_response(base="web", palette=palette)


async def handle_app_asset(request: web.Request) -> web.Response:
    """Отдаёт файлы из dist/assets только по белому списку расширений.

    Имя файла берём из маршрута с проверкой: никаких «/» и «..», только
    [A-Za-z0-9._-] — иначе был бы чтение произвольных файлов сервера.
    """
    name = request.match_info["name"]
    suffix = Path(name).suffix.lower()
    if suffix not in _ALLOWED_EXT or not _SAFE_ASSET.fullmatch(name):
        logger.warning("miniapp asset rejected (name/ext): %r", name)
        return web.Response(status=404)
    path = DIST_DIR / "assets" / name
    root = (DIST_DIR / "assets").resolve()
    # вторая линия защиты: файл обязан остаться внутри assets/
    if not path.is_file() or not path.resolve().is_relative_to(root):
        logger.warning("miniapp asset NOT FOUND on disk: %s (dist=%s exists=%s)",
                       path, DIST_DIR, DIST_DIR.is_dir())
        return web.Response(status=404)
    logger.info("miniapp asset served: %s (%d bytes)", name, path.stat().st_size)
    # Сжатие на лету: ассеты неизменяемы (хэш в имени), поэтому сжатые байты
    # держим в памяти процесса — первый ответ сжимает, дальше отдаём готовое.
    # Без этого JS уходил как 590 КБ вместо ~170 КБ.
    if suffix in (".js", ".css", ".svg", ".json") and "gzip" in request.headers.get("Accept-Encoding", ""):
        body = _gzip_cached(path)
        return web.Response(
            body=body,
            content_type=_ASSET_MIME.get(suffix, "application/octet-stream"),
            headers={"Cache-Control": _ASSET_CACHE, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return web.Response(
        body=path.read_bytes(),
        content_type=_ASSET_MIME.get(suffix, "application/octet-stream"),
        headers={"Cache-Control": _ASSET_CACHE, "Vary": "Accept-Encoding"},
    )


def setup_miniapp_routes(app: web.Application) -> None:
    app.router.add_get("/app", handle_app_index)
    app.router.add_get("/app/", handle_app_index)
    # vite пишет в index относительные ./assets/…: при открытии /app/ (со слэшем)
    # они резолвятся в /app/assets/… — этот путь тоже должен отдавать файлы,
    # а не фолбэк на index (регистрация ДО catch-all /app/{tail}).
    app.router.add_get("/app/assets/{name}", handle_app_asset)
    app.router.add_get("/app/{tail:.*}", handle_app_index)
    app.router.add_get("/assets/{name}", handle_app_asset)

    # Браузерная версия: тот же бандл под /web (ссылки внутри переписаны на
    # ./web/assets/…), вход — через Telegram Login Widget (см. api/handlers).
    app.router.add_get("/web", handle_web_index)
    app.router.add_get("/web/", handle_web_index)
    app.router.add_get("/web/assets/{name}", handle_app_asset)
    app.router.add_get("/web/{tail:.*}", handle_web_index)
