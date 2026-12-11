"""Локальный стенд: раздаёт собранный мини-апп и заглушки /api.

Нужен, чтобы воспроизводить экраны (например, админку) в браузере без
настоящей авторизации. Не для прода: запускать вручную.
"""
from __future__ import annotations

import json
import pathlib

from aiohttp import web

DIST = pathlib.Path("src/shop/web/miniapp/dist")

ME = {"role": "owner", "display_name": "Владелица", "contact_shared": True}

STATS = {
    "revenue_period": "1000.00",
    "revenue_by_period": {"day": "100.00", "week": "500.00", "month": "1000.00", "year": "9000.00"},
    "revenue_total": "9000.00",
    "orders_by_status": {"new": 2, "approved": 1, "assembling": 0, "shipped": 1, "completed": 3, "cancelled": 0},
    "total_customers": 4,
    "repeat_customers": 1,
    "top_products": [{"title": "Мёд", "qty": 3, "unit": "шт"}],
    "by_source": {"miniapp_max": 3},
}

STUBS = {
    "/api/me": ME,
    "/api/header-photo": {"url": None},
    "/api/cart": {"items": [], "total": "0", "count": 0},
    "/api/categories": [],
    "/api/owner/orders": {"orders": []},
    "/api/owner/products": [],
    "/api/owner/categories": [],
    "/api/owner/stats": STATS,
    "/api/owner/stock": {"rows": [], "csv": "", "filename": "stock.csv"},
    "/api/delivery-options": [],
    "/api/promo": [],
}


async def index(_request: web.Request) -> web.StreamResponse:
    html = (DIST / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="./', 'href="/app/').replace('src="./', 'src="/app/')
    return web.Response(text=html, content_type="text/html")


async def asset(request: web.Request) -> web.StreamResponse:
    name = request.match_info["name"]
    path = DIST / "assets" / name
    if not path.is_file():
        return web.Response(status=404)
    return web.FileResponse(path)


async def api(request: web.Request) -> web.StreamResponse:
    path = request.path
    if path == "/api/catalog":
        return web.json_response({"categories": [], "products": [], "total": 0, "has_more": False})
    if path in STUBS:
        return web.json_response(STUBS[path])
    if path.startswith("/api/owner/stats/"):
        return web.json_response(STATS)
    return web.json_response({})


def main() -> None:
    app = web.Application()
    app.router.add_get("/app", index)
    app.router.add_get("/app/", index)
    app.router.add_get("/app/assets/{name}", asset)
    app.router.add_get("/app/{tail:.*}", index)
    app.router.add_route("*", "/api/{tail:.*}", api)
    web.run_app(app, host="127.0.0.1", port=8791, print=None)


main()
