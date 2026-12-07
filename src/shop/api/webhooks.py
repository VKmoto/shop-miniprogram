"""HTTP-транспорт: приёмники вебхуков и health.

Принципы (ARCHITECTURE §10):
- секрет проверяется ДО любой бизнес-логики;
- ответ 200 мгновенно, нормализованное событие — в очередь воркеров;
- битый JSON отвечаем 200 (мессенджер не должен ретраить мусор), пишем лог.
"""
from __future__ import annotations

import json
import logging

from aiohttp import web

from shop.kit.webhook_secret import verify_max_request, verify_telegram_request

logger = logging.getLogger("shop.api")


def make_webhook_handler(platform: str, dispatcher) -> web.View | object:
    """Фабрика aiohttp-обработчика вебхува для платформы ('telegram'|'max').

    dispatcher: объект с методами submit_max(raw)/submit_telegram(raw) (Router).
    """
    verify = verify_max_request if platform == "max" else verify_telegram_request

    async def handle(request: web.Request) -> web.Response:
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
        submit = dispatcher.submit_max if platform == "max" else dispatcher.submit_telegram
        if not submit(raw):
            # очередь переполнена — попросим доставить позже
            return web.Response(status=503)
        return web.Response(status=200)

    return handle


def setup_webhook_routes(app: web.Application, router) -> None:
    app.router.add_post("/webhooks/telegram", make_webhook_handler("telegram", router))
    app.router.add_post("/webhooks/max", make_webhook_handler("max", router))
