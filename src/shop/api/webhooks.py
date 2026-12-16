"""HTTP-транспорт: приёмники вебхуков и health.

Принципы (ARCHITECTURE §10):
- секрет проверяется ДО любой бизнес-логики;
- ответ 200 мгновенно, нормализованное событие — в очередь воркеров;
- битый JSON отвечаем 200 (мессенджер не должен ретраить мусор), пишем лог.

Мультитенантность: маршрут `/t/<slug>/<platform>` (host hooks.aikeybot.ru)
обслуживает бот конкретного магазина. Tenant-контекст ставит middleware; здесь
выбирается диспетчер этого магазина и его собственный секрет вебхука.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from aiohttp import web
from sqlalchemy.exc import IntegrityError

from shop.kit.webhook_secret import verify_max_request, verify_telegram_request
from shop.outbox.ingest import ingest_webhook
from shop.tenant_runtime import current_tenant

logger = logging.getLogger("shop.api")


def make_webhook_handler(
    platform: str, dispatcher: Any, runtime: Any = None
) -> web.View | object:
    """Фабрика aiohttp-обработчика вебхува для платформы ('telegram'|'max').

    dispatcher: объект с методами submit_max(raw)/submit_telegram(raw) (Router).
    runtime: TenantRuntime для маршрутов /t/<slug>/... и мультитенантного режима.
    """
    verify = verify_max_request if platform == "max" else verify_telegram_request

    async def handle(request: web.Request) -> web.Response:
        ctx = current_tenant()
        if runtime is not None and ctx is None and request.path.startswith("/t/"):
            return web.Response(status=404, text="unknown shop")
        if not verify(request):
            # 403: мессенджер перестанет слать до починки секрета; это заметно в логах
            return web.Response(status=403, text="forbidden")
        try:
            raw = await request.json()
        except Exception:
            logger.warning("вебхук %s: не-JSON тело от %s", platform, request.remote)
            return web.Response(status=200)   # не провоцируем ретраи
        if platform == "max":
            # Диагностика: виден реальный формат события MAX (update_type, поля).
            # Уберём, когда структура подтверждена прод-логами.
            logger.info("max webhook: %s", json.dumps(raw, ensure_ascii=False)[:2000])

        if runtime is not None and ctx is not None:
            # Durable-путь: сначала inbox+outbox в tenant DB, потом 200.
            # Обработка — tenant-воркером (с повторами и без потери при рестарте).
            token = ctx.telegram_token if platform == "telegram" else ctx.max_token
            if not token:
                return web.Response(status=404, text="platform disabled")
            try:
                async with ctx.database.session() as session:
                    await ingest_webhook(session, platform, raw)
            except IntegrityError:
                # Параллельный дубль того же update — это нормально, отвечаем 200.
                logger.info("вебхук %s: дубль от %s", platform, request.remote)
            return web.Response(status=200)

        target = dispatcher
        submit = target.submit_max if platform == "max" else target.submit_telegram
        if not submit(raw):
            # очередь переполнена — попросим доставить позже
            return web.Response(status=503)
        return web.Response(status=200)

    return handle


def setup_webhook_routes(
    app: web.Application, router: Any, runtime: Any = None
) -> None:
    app.router.add_post("/webhooks/telegram", make_webhook_handler("telegram", router, runtime))
    app.router.add_post("/webhooks/max", make_webhook_handler("max", router, runtime))
    if runtime is not None:
        # Центральный host hooks.aikeybot.ru: /t/<slug>/telegram и /t/<slug>/max.
        # Tenant-контекст (и проверка секрета) берутся из middleware/контекста.
        app.router.add_post(
            "/t/{slug}/telegram", make_webhook_handler("telegram", router, runtime)
        )
        app.router.add_post(
            "/t/{slug}/max", make_webhook_handler("max", router, runtime)
        )
