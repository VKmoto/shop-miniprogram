"""Точка входа: aiohttp-сервер (вебхуки + API + статика мини-аппа).

Запуск:  python -m shop.main
"""
import asyncio

from aiohttp import web

from shop import config

logger = config.logger


async def handle_health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", handle_health)
    # /webhooks/telegram, /webhooks/max, /api/*, /media, /app — Этапы 2+
    return app


def main() -> None:
    config.logger.info("shop v%s, tz=%s", config.APP_VERSION, config.TIMEZONE)
    web.run_app(create_app(), host="0.0.0.0", port=config.PORT)


if __name__ == "__main__":
    main()
