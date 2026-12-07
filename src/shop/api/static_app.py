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

import logging
import re
from pathlib import Path

from aiohttp import web

logger = logging.getLogger("shop.api")

# безопасное имя ассета: только файлы vite (хэшированные имена), без слэшей
_SAFE_ASSET = re.compile(r"[A-Za-z0-9._-]{1,200}")

# расширения, которые отдаём из dist/assets
_ALLOWED_EXT = {".js", ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".woff",
                ".woff2", ".ico", ".webmanifest", ".json"}

# src/shop/api/static_app.py -> src/shop/web/miniapp/dist
DIST_DIR = Path(__file__).resolve().parents[1] / "web" / "miniapp" / "dist"

# Именованные ассеты vite содержат хэш в имени → можно кэшировать надолго.
_ASSET_CACHE = "public, max-age=31536000, immutable"
# index.html — ТОЧКА ВХОДА: имя файла одно и то же, а ссылки внутри ведут на
# assets с новыми хэшами после каждой пересборки. Кэшировать его нельзя НИКАК:
# вебвью Telegram/MAX кэширует agressивно, и старый index ссылается на удалённые
# ассеты → белый экран. no-store + no-transform запрещают кэш и подмену контента.
_HTML_CACHE = "no-store, no-cache, max-age=0, must-revalidate, no-transform"


def _index_response(*, status: int = 200) -> web.Response:
    index = DIST_DIR / "index.html"
    if not index.is_file():
        logger.error("мини-апп: не найден %s — соберите бандл (vite build) и закоммитьте dist/", index)
        return web.Response(
            status=503, content_type="text/plain", charset="utf-8",
            text="Мини-апп не собран: отсутствует dist/index.html.",
        )
    return web.Response(
        status=status, body=index.read_bytes(),
        content_type="text/html", charset="utf-8", headers={"Cache-Control": _HTML_CACHE},
    )


async def handle_app_index(request: web.Request) -> web.Response:
    """/app и всё внутри — SPA (роутер хешевый, deep-link читает query)."""
    return _index_response()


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
    return web.Response(
        body=path.read_bytes(), headers={"Cache-Control": _ASSET_CACHE},
    )


async def handle_diag(request: web.Request) -> web.Response:
    """ВРЕМЕННАЯ диагностика (убрать после отладки мини-аппа на Amvera).

    Показывает глазами контейнера: где лежит DIST_DIR, что в нём есть, и как
    aiohttp видит сам запрос (путь/заголовки после envoy).
    """
    import json as _json

    def _ls(p: Path) -> list[str]:
        try:
            return sorted(x.name for x in p.iterdir())
        except OSError as exc:
            return [f"<ошибка: {exc}>"]

    assets_dir = DIST_DIR / "assets"
    wanted = "index-CVWEG2BP.js"
    wanted_path = assets_dir / wanted
    payload = {
        "module_file": __file__,
        "DIST_DIR": str(DIST_DIR),
        "dist_exists": DIST_DIR.is_dir(),
        "dist_index_exists": (DIST_DIR / "index.html").is_file(),
        "dist_listing": _ls(DIST_DIR),
        "assets_dir_exists": assets_dir.is_dir(),
        "assets_listing": _ls(assets_dir),
        "wanted_exists": wanted_path.is_file(),
        "wanted_size": wanted_path.stat().st_size if wanted_path.is_file() else None,
        "request": {
            "method": request.method,
            "path": request.path,
            "rel_url": str(request.rel_url),
            "raw_path": request.raw_path,
            "headers": dict(request.headers),
        },
    }
    logger.info("miniapp diag: %s", payload)
    return web.Response(
        status=200, content_type="application/json", charset="utf-8",
        text=_json.dumps(payload, ensure_ascii=False, indent=2, default=str),
    )


def setup_miniapp_routes(app: web.Application) -> None:
    app.router.add_get("/app", handle_app_index)
    app.router.add_get("/app/", handle_app_index)
    # ВРЕМЯННО (отладка мини-аппа на Amvera): /app/___diag — снимок dist глазами
    # контейнера. УБРАТЬ после диагностики.
    app.router.add_get("/app/___diag", handle_diag)
    # vite пишет в index относительные ./assets/…: при открытии /app/ (со слэшем)
    # они резолвятся в /app/assets/… — этот путь тоже должен отдавать файлы,
    # а не фолбэк на index (регистрация ДО catch-all /app/{tail}).
    app.router.add_get("/app/assets/{name}", handle_app_asset)
    app.router.add_get("/app/{tail:.*}", handle_app_index)
    app.router.add_get("/assets/{name}", handle_app_asset)
