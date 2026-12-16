"""Точка входа: aiohttp-сервер (вебхуки + API + статика мини-аппа).

Запуск:  python -m shop.main
"""
from __future__ import annotations

import asyncio

from aiohttp import web
from aiohttp.web import AppKey

from shop import config
from shop.api.dispatcher import Dispatcher, DISPATCHER_KEY
from shop.api.webhooks import setup_webhook_routes
from shop.api.handlers import (
    setup_api_routes,
    api_middleware_errorhandler_factory,
    DB_KEY,
    HTTP_KEY,
)
from shop.api.promo_handlers import setup_promo_routes
from shop.api.static_app import setup_miniapp_routes
from shop.bot import setup_bot
from shop.db.session import Database
from shop.media.lazy import LazyTGDownload
from shop.media.limits import MAX_REQUEST_BODY_BYTES
from shop.media.proxy import MediaDeps

logger = config.logger

MEDIA_DEPS_KEY: AppKey[MediaDeps] = AppKey("media_deps", MediaDeps)


@web.middleware
async def _timing_middleware(request: web.Request, handler):
    """Пишем в лог медленные запросы и сбрасываем кэш после любой записи."""
    import time

    from shop.api.cache import invalidate_all

    started = time.monotonic()
    response = await handler(request)
    elapsed_ms = (time.monotonic() - started) * 1000
    if elapsed_ms > 800:
        logger.warning(
            "медленный запрос %s %s — %.0f мс", request.method, request.path, elapsed_ms,
        )
    # любое изменение могло затронуть каталог или заказы — кэш сбрасываем
    if request.method != "GET":
        invalidate_all()
    return response


async def handle_health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def create_app(dispatcher: Dispatcher | None = None,
               database: Database | None = None) -> web.Application:
    # Локаль интерфейса бота берём из env (config.LOCALE) — переключение без правок
    # кода (DoD Этапа 10): поменять LOCALE=en в окружении Amvera, не трогая Python.
    from shop.kit.i18n import set_locale
    set_locale(config.LOCALE)

    # client_max_size — потолок multipart-тела загрузки (видео до 50 МБ); без него
    # aiohttp обрезает тело на 1 МиБ, и крупные файлы падали бы раньше валидатора.
    app = web.Application(
        middlewares=[_timing_middleware, api_middleware_errorhandler_factory()],
        client_max_size=MAX_REQUEST_BODY_BYTES,
    )
    app.router.add_get("/", handle_health)
    app[DISPATCHER_KEY] = dispatcher or Dispatcher()
    app[DB_KEY] = database or Database()
    # Общая исходящая HTTP-сессия для подбора ПВЗ (shop.services.delivery):
    # лениво создаётся в обработчике _get_http_session при первом запросе —
    # так TestClient получает сессию в своём loop, а прод переиспользует соединения.
    app[HTTP_KEY] = None
    # Прокси /media: ленивые сетевые клиенты (поднимаются при первом запросе),
    # MAX-клиент общий с адаптером через MaxAPI (свой токен).
    lazy_tg = LazyTGDownload()
    app[MEDIA_DEPS_KEY] = MediaDeps(database=app[DB_KEY], tg_bot=lazy_tg,
                                    max_client=None)

    async def _on_startup(_app):
        from shop.messengers.max_client import MaxAPI
        if config.MAX_BOT_TOKEN:
            _app[MEDIA_DEPS_KEY].max_client = MaxAPI(config.MAX_BOT_TOKEN)

    async def _on_shutdown(_app):
        # отменяем фоновое досоздание постеров, если ещё идёт
        posters_task = _app.get("posters_task")
        if posters_task is not None and not posters_task.done():
            posters_task.cancel()
        max_photos_task = _app.get("max_photos_task")
        if max_photos_task is not None and not max_photos_task.done():
            max_photos_task.cancel()
        # dispatcher.stop() синхронный (джойнит потоки воркеров) — не await!
        _app[DISPATCHER_KEY].stop()
        await lazy_tg.close()
        mc = _app[MEDIA_DEPS_KEY].max_client
        if mc is not None:
            await mc.close()
        hs = _app.get(HTTP_KEY)
        if hs is not None and not hs.closed:
            await hs.close()
        await _app[DB_KEY].dispose()

    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    setup_bot(app[DISPATCHER_KEY], app[DB_KEY])
    setup_webhook_routes(app, app[DISPATCHER_KEY])
    setup_api_routes(app)
    setup_promo_routes(app)
    # Публичный машинный API для внешних агентов (/v1/*) + админские ручки агентов.
    # Ветка feature/agent-api: в прод текущей владелицы не идёт.
    from shop.api.agent_handlers import setup_agent_routes

    setup_agent_routes(app)
    setup_miniapp_routes(app)  # /app — React SPA из web/miniapp/dist (коммитится в repo)
    return app


async def _start_media_background_tasks(_app):
    """Фоновые задачи по медиа — ТОЛЬКО в реальном приложении (main()).

    В тестах create_app() используется с TestClient; фоновые задачи там
    стартовали параллельно с drop_all/create_all и подвешивали прогон на
    блокировках Postgres. Поэтому запускаем их только в проде.
    """
    # Постеры старых видео (первый кадр): без них в списках мелькает плеер.
    # Фоном, чтобы не тормозить старт; ошибки не роняют приложение.
    async def _posters():
        try:
            from shop.media.upload import backfill_posters

            await backfill_posters(_app[DB_KEY])
        except Exception:  # noqa: BLE001
            config.logger.exception("постеры видео: досоздание не удалось")

    _app["posters_task"] = asyncio.create_task(_posters())

    # Шаг 1 ускорения: старые фото из Telegram переносим в MAX (прямые
    # CDN-ссылки покупателю). Только когда реально есть оба бота; ошибки
    # не должны ронять старт и повторятся при следующем деплое.
    async def _max_photos():
        try:
            if not (config.TELEGRAM_BOT_TOKEN and config.MAX_BOT_TOKEN):
                return
            from shop.media.upload import backfill_max_photos

            deps = _app[MEDIA_DEPS_KEY]
            while True:
                moved = await backfill_max_photos(deps, limit=5)
                if not moved:
                    break
                await asyncio.sleep(2.0)
        except Exception:  # noqa: BLE001
            config.logger.exception("перенос фото в MAX не удался")

    _app["max_photos_task"] = asyncio.create_task(_max_photos())


def main() -> None:
    config.logger.info("shop v%s, tz=%s", config.APP_VERSION, config.TIMEZONE)

    # Схема БД: контейнер на Amvera эфемерный, руками `alembic upgrade` там не
    # запустить. Накатываем миграции до head при старте (идемпотентно). Ошибку
    # не пробрасываем: бот и вебхуки должны подняться даже с «просевшей» базой —
    # API в этом случае и так отвечает 503 и пишет причину в лог.
    from shop.db.migrate import upgrade_to_head

    upgrade_to_head()

    app = create_app()
    # Фоновые задачи по медиа — только в проде (в тестах не нужны и мешают
    # изолированным TestClient-фикстурам; см. комментарий у функции).
    app.on_startup.append(_start_media_background_tasks)
    dispatcher = app[DISPATCHER_KEY]
    dispatcher.start()

    # Фоновые job'ы (напоминания/очистка/сторож). Стартуем в on_startup — там
    # event loop уже запущен (web.run_app его создаёт), и планировщик поймает
    # именно главный loop aiohttp. create_app остаётся чистым для TestClient.
    from shop.jobs import setup_jobs
    scheduler = setup_jobs(dispatcher, app[DB_KEY])

    async def _start_scheduler(_app):
        scheduler.start()

    async def _stop_scheduler(_app):
        # ждём активно, чтобы фоновая задача не осталась висящей; но не дольше
        # завершения shutdown. Останавливаем ПЕРЕД dispatcher.stop()/dispose().
        scheduler.shutdown(wait=False)

    app.on_startup.append(_start_scheduler)
    app.on_shutdown.insert(0, _stop_scheduler)  # раньше очистки диспетчера/БД

    async def _backfill_categories(_app):
        """Старые товары без раздела → первый попавшийся раздел (один раз при старте)."""
        try:
            from shop.db import catalog_repo

            async with _app[DB_KEY].session() as session:
                moved = await catalog_repo.assign_missing_product_categories(session)
            if moved:
                config.logger.info("товары без раздела: присвоено %s позициям", moved)
        except Exception:  # noqa: BLE001 — разметка не должна ронять старт
            config.logger.exception("не удалось присвоить разделы товарам без раздела")

    app.on_startup.append(_backfill_categories)

    # Очистка (stop воркеров, клиенты /media, движок БД) — в on_shutdown у create_app.
    web.run_app(app, host="0.0.0.0", port=config.PORT)


if __name__ == "__main__":
    main()
