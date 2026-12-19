"""Точка входа: aiohttp-сервер (вебхуки + API + статика мини-аппа).

Запуск:  python -m shop.main
"""
from __future__ import annotations

import asyncio

from aiohttp import web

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
from shop.media.proxy import MEDIA_DEPS_KEY, MediaDeps
from shop.tenant_runtime import TENANT_RUNTIME_KEY, TenantDatabaseRouter

logger = config.logger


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
    from shop.control.settings import admin_host

    host = (request.host or "").split(":", 1)[0].strip().lower()
    if host == admin_host():
        raise web.HTTPFound("/admin/")
    return web.Response(text="ok")


def create_app(dispatcher: Dispatcher | None = None,
               database: Database | None = None) -> web.Application:
    # Локаль интерфейса бота берём из env (config.LOCALE) — переключение без правок
    # кода (DoD Этапа 10): поменять LOCALE=en в окружении Amvera, не трогая Python.
    from shop.kit.i18n import set_locale
    set_locale(config.LOCALE)

    legacy_db = database or Database()

    # Мультитенантный рантайм включается флагом (этап 7). Пока флаг выключен,
    # ни middleware, ни tenant-диспетчеры не создаются.
    runtime = None
    if config.MULTITENANT_RUNTIME_ENABLED:
        from shop.control.runtime import TenantRuntime

        runtime = TenantRuntime(legacy_db, legacy_slug=config.SHOP_LEGACY_SLUG)

    middlewares = [_timing_middleware]
    if runtime is not None:
        middlewares.append(runtime.make_middleware())
    middlewares.append(api_middleware_errorhandler_factory())

    # client_max_size — потолок multipart-тела загрузки (видео до 50 МБ); без него
    # aiohttp обрезает тело на 1 МиБ, и крупные файлы падали бы раньше валидатора.
    app = web.Application(
        middlewares=middlewares,
        client_max_size=MAX_REQUEST_BODY_BYTES,
    )
    app.router.add_get("/", handle_health)
    # В мультитенантном режиме вебхуки идут через tenant-контекст, а не через
    # legacy-диспетчер. Создавать его воркеры без токенов бессмысленно (aiogram
    # падает с TokenValidationError) — в рантайме legacy остаётся «пустым»,
    # только для совместимости setup_bot/setup_webhook_routes.
    if config.MULTITENANT_RUNTIME_ENABLED and not config.TELEGRAM_BOT_TOKEN and not config.MAX_BOT_TOKEN:
        legacy_dispatcher = Dispatcher(platforms=[])
    else:
        legacy_dispatcher = dispatcher or Dispatcher()
    app["legacy_dispatcher"] = legacy_dispatcher
    if runtime is not None:
        from shop.control.runtime import TenantDispatcherRouter

        app[DISPATCHER_KEY] = TenantDispatcherRouter(runtime, legacy_dispatcher)
    else:
        app[DISPATCHER_KEY] = legacy_dispatcher
    app[DB_KEY] = TenantDatabaseRouter(legacy_db) if runtime is not None else legacy_db
    if runtime is not None:
        app[TENANT_RUNTIME_KEY] = runtime
    # Общая исходящая HTTP-сессия для подбора ПВЗ (shop.services.delivery):
    # лениво создаётся в обработчике _get_http_session при первом запросе —
    # так TestClient получает сессию в своём loop, а прод переиспользует соединения.
    app[HTTP_KEY] = None
    # Прокси /media: ленивые сетевые клиенты (поднимаются при первом запросе),
    # MAX-клиент общий с адаптером через MaxAPI (свой токен).
    legacy_lazy_tg = LazyTGDownload()
    legacy_deps = MediaDeps(database=legacy_db, tg_bot=legacy_lazy_tg, max_client=None)
    app["legacy_media_deps"] = legacy_deps
    if runtime is not None:
        from shop.control.runtime import MediaDepsRouter

        media_router = MediaDepsRouter(runtime, legacy_deps)
        app[MEDIA_DEPS_KEY] = media_router
        app["media_deps_router"] = media_router
    else:
        app[MEDIA_DEPS_KEY] = legacy_deps

    async def _on_startup(_app):
        from shop.messengers.max_client import MaxAPI
        if config.MAX_BOT_TOKEN:
            _app["legacy_media_deps"].max_client = MaxAPI(config.MAX_BOT_TOKEN)

    async def _on_shutdown(_app):
        # отменяем фоновое досоздание постеров, если ещё идёт
        posters_task = _app.get("posters_task")
        if posters_task is not None and not posters_task.done():
            posters_task.cancel()
        max_photos_task = _app.get("max_photos_task")
        if max_photos_task is not None and not max_photos_task.done():
            max_photos_task.cancel()
        tg_copies_task = _app.get("tg_copies_task")
        if tg_copies_task is not None and not tg_copies_task.done():
            tg_copies_task.cancel()
        if runtime is not None:
            await runtime.close()
        # dispatcher.stop() синхронный (джойнит потоки воркеров) — не await!
        _app[DISPATCHER_KEY].stop()
        legacy = _app["legacy_media_deps"]
        await legacy.tg_bot.close()
        mc = legacy.max_client
        if mc is not None:
            await mc.close()
        hs = _app.get(HTTP_KEY)
        if hs is not None and not hs.closed:
            await hs.close()
        await _app[DB_KEY].dispose()

    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    setup_bot(legacy_dispatcher, app[DB_KEY])
    setup_webhook_routes(app, legacy_dispatcher, runtime)
    setup_api_routes(app)
    setup_promo_routes(app)
    # Публичный машинный API для внешних агентов (/v1/*) + админские ручки агентов.
    # Ветка feature/agent-api: в прод текущей владелицы не идёт.
    from shop.api.agent_handlers import setup_agent_routes

    setup_agent_routes(app)
    setup_miniapp_routes(app)  # /app — React SPA из web/miniapp/dist (коммитится в repo)
    from shop.control.panel import setup_panel_routes

    setup_panel_routes(app)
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

            deps = _app["legacy_media_deps"]
            while True:
                moved = await backfill_max_photos(deps, limit=5)
                if not moved:
                    break
                await asyncio.sleep(2.0)
        except Exception:  # noqa: BLE001
            config.logger.exception("перенос фото в MAX не удался")

    _app["max_photos_task"] = asyncio.create_task(_max_photos())

    # Обратный перенос: медиа, загруженные только в MAX, доснимаем в Telegram
    # (иначе «Отправить мне» в Telegram теряет фото — Telegram не принимает
    # MAX-токены как медиа). Работает через runtime-контекст каждого магазина.
    async def _tg_copies():
        try:
            from shop.control.runtime import TenantRuntime
            from shop.media.upload import backfill_tg_copies
            from shop.tenant_runtime import set_current_tenant

            runtime = _app.get(TENANT_RUNTIME_KEY)
            if not isinstance(runtime, TenantRuntime):
                return
            contexts = await runtime.active_contexts()
            for ctx in contexts:
                token = set_current_tenant(ctx)
                try:
                    deps = runtime.get_media_deps(ctx)
                    while True:
                        made = await backfill_tg_copies(deps, limit=5)
                        if not made:
                            break
                        await asyncio.sleep(2.0)
                except Exception:  # noqa: BLE001 — один магазин не валит остальные
                    config.logger.exception(
                        "бэкфилл TG-копий не удался для магазина %s", ctx.slug
                    )
                finally:
                    from shop.tenant_runtime import reset_current_tenant

                    reset_current_tenant(token)
        except Exception:  # noqa: BLE001
            config.logger.exception("бэкфилл TG-копий не удался")

    _app["tg_copies_task"] = asyncio.create_task(_tg_copies())


def main() -> None:
    config.logger.info("shop v%s, tz=%s", config.APP_VERSION, config.TIMEZONE)

    # Схема БД: контейнер на Amvera эфемерный, руками `alembic upgrade` там не
    # запустить. Накатываем миграции до head при старте (идемпотентно). Ошибку
    # не пробрасываем: бот и вебхуки должны подняться даже с «просевшей» базой —
    # API в этом случае и так отвечает 503 и пишет причину в лог.
    from shop.db.migrate import upgrade_all_tenants, upgrade_to_head

    upgrade_to_head()
    # ВСЕ магазины платформы (tenant'ы) получают миграции одновременно — правило
    # из AGENTS.md. Работает только при заданном CONTROL_DATABASE_URL; иначе
    # функция тихо выходит. Ошибки каждой базы — в лог, старт не роняют.
    upgrade_all_tenants()

    app = create_app()
    # Фоновые задачи по медиа — только в проде (в тестах не нужны и мешают
    # изолированным TestClient-фикстурам; см. комментарий у функции).
    app.on_startup.append(_start_media_background_tasks)
    dispatcher = app[DISPATCHER_KEY]
    dispatcher.start()

    # Фоновые job'ы (напоминания/очистка/сторож). Стартуем в on_startup — там
    # event loop уже запущен (web.run_app его создаёт), и планировщик поймает
    # именно главный loop aiohttp. create_app остаётся чистым для TestClient.
    # При включённом мультитенантном рантайме периодические задачи ставит
    # отдельный worker через outbox; legacy-планировщик не запускаем.
    scheduler = None
    if not config.MULTITENANT_RUNTIME_ENABLED:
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
