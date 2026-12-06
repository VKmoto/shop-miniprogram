"""Вебхук-сторож: проверяет доступность ботов и presence вебхуков, иначе реконнект.

Смысл: после рестарта/переезда на Amvera вебхук мог «слететь» (бот жив, но
апдейты к нам не приходят). Раз в watchdog_min минут для каждой ВКЛЮЧЁННОЙ
платформы:
  1) `get_me()` — проверка, что токен валиден и сеть до платформы есть;
  2) `register_webhook(WEBHOOK_URL, WEBHOOK_SECRET)` — идемпотентная переустановка
     вебхува (и если его нет, и если надо переписать на текущий URL).

`check_webhooks(adapters, ...)` принимает ГОТОВЫЙ dict platform→адаптер — это
точка инъекции для тестов (подставляем фейки без сети). Адаптеры создаются и
закрываются здесь же (свои aiohttp-сессии).

Возвращает True, если все платформы «здоровы» (get_me ответил), иначе False.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from shop import config

logger = logging.getLogger("shop.jobs.watchdog")

# Куда каждое приложение принимает вебхуки (см. shop.api.webhooks.setup_webhook_routes).
# WEBHOOK_URL в env — БАЗОВЫЙ домен (он же идёт в ссылки мини-аппа …/app), поэтому
# путь платформы достраиваем здесь, а не заставляем оператора вписывать его в env.
_WEBHOOK_SUFFIX = {"telegram": "/webhooks/telegram", "max": "/webhooks/max"}


def webhook_url_for(base: str, platform: str) -> str:
    """Полный URL вебхува платформы из базового домена: база + суффикс маршрута.

    Суффикс известен только приложению (это наши маршруты в aiohttp), поэтому
    сторож обязан достраивать его сам — иначе register_webhook укажет Telegram
    на корень, где висит лишь health, и апдейты дадут 404 (реальный баг, из-за
    которого бот молчал на Amvera).
    """
    suffix = _WEBHOOK_SUFFIX.get(platform, "")
    return f"{base.rstrip('/')}{suffix}"


def enabled_platforms() -> list[str]:
    """Платформы с выставленным токеном (одинаковые правила, что у Dispatcher)."""
    out: list[str] = []
    if config.TELEGRAM_BOT_TOKEN:
        out.append("telegram")
    if config.MAX_BOT_TOKEN:
        out.append("max")
    return out


def build_default_adapters(platforms: Optional[list[str]] = None) -> dict[str, Any]:
    """Создать РЕАЛЬНЫЕ адаптеры для включённых платформ (для prod-вызова job'а)."""
    platforms = platforms if platforms is not None else enabled_platforms()
    adapters: dict[str, Any] = {}
    for p in platforms:
        if p == "telegram":
            from shop.messengers.telegram import TelegramAdapter
            adapters["telegram"] = TelegramAdapter()
        elif p == "max":
            from shop.messengers.max import MaxAdapter
            adapters["max"] = MaxAdapter()
    return adapters


async def check_webhooks(adapters: dict[str, Any], *,
                         url: Optional[str] = None,
                         secret: Optional[str] = None) -> bool:
    """Проверить каждую платформу и при проблеме (или всегда) переустановить вебхув.

    url/secret по умолчанию — из config (WEBHOOK_URL / WEBHOOK_SECRET).
    Адаптеры закрываются в finally. Возвращает True, если get_me ответил у всех.
    """
    url = url if url is not None else config.WEBHOOK_URL
    secret = secret if secret is not None else (config.WEBHOOK_SECRET or "")
    healthy = True

    for platform, adapter in adapters.items():
        ok = False
        try:
            me = await adapter.get_me()
            # get_me → (id, username); пустой id == бот недоступен.
            if me and me[0]:
                ok = True
                logger.info("watchdog %s: бот онлайн (id=%s)", platform, me[0])
            else:
                logger.warning("watchdog %s: get_me вернул пустой id — реконнект", platform)
        except Exception:  # noqa: BLE001 — фоновый job не должен падать на одной платформе
            logger.exception("watchdog %s: get_me упал — реконнект", platform)

        # Идемпотентно переустанавливаем вебхув: и когда бот «слетел», и для
        # профилактики (API-метод set_webhook просто перезаписывает текущий URL).
        # Платформенный суффикс маршрута достраиваем из базового домена — см.
        # webhook_url_for (без него Telegram/MAX получали URL без пути и молчали).
        if url:
            full_url = webhook_url_for(url, platform)
            try:
                res = await adapter.register_webhook(full_url, secret)
                logger.info("watchdog %s: register_webhook(%s) → %s", platform, full_url, res)
            except Exception:  # noqa: BLE001
                logger.exception("watchdog %s: register_webhook упал", platform)
                ok = False
        else:
            logger.warning("watchdog %s: WEBHOOK_URL пуст — вебхув не переустановлен", platform)

        healthy = healthy and ok

    # Закрываем временные адаптеры (свои aiohttp-сессии).
    for adapter in adapters.values():
        close = getattr(adapter, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                logger.exception("watchdog: close адаптера упал")

    return healthy
