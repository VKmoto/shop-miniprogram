"""Точка входа: aiohttp-сервер (вебхуки + API + статика мини-аппа).

Запуск:  python -m shop.main
"""
from __future__ import annotations

from aiohttp import web
from aiohttp.web import AppKey

from shop import config
from shop.api.dispatcher import Dispatcher
from shop.api.webhooks import setup_webhook_routes
from shop.api.handlers import (
    setup_api_routes,
    api_middleware_errorhandler_factory,
    DB_KEY,
)
from shop.db.session import Database

logger = config.logger

DISPATCHER_KEY: AppKey[Dispatcher] = AppKey("dispatcher", Dispatcher)


async def handle_health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def create_app(dispatcher: Dispatcher | None = None,
               database: Database | None = None) -> web.Application:
    app = web.Application(middlewares=[api_middleware_errorhandler_factory()])
    app.router.add_get("/", handle_health)
    app[DISPATCHER_KEY] = dispatcher or Dispatcher()
    app[DB_KEY] = database or Database()
    setup_webhook_routes(app, app[DISPATCHER_KEY])
    setup_api_routes(app)
    # /media (прокси фото/видео из мессенджеров) и /app (статика мини-аппа) — Этап 3
    return app


def main() -> None:
    config.logger.info("shop v%s, tz=%s", config.APP_VERSION, config.TIMEZONE)
    app = create_app()
    dispatcher = app[DISPATCHER_KEY]
    dispatcher.start()

    async def _on_shutdown(_app):
        dispatcher.stop()
        await _app[DB_KEY].dispose()

    app.on_shutdown.append(_on_shutdown)
    web.run_app(app, host="0.0.0.0", port=config.PORT)


if __name__ == "__main__":
    main()
