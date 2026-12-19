"""Диспетчер: нормализация входящих и доставка доменным хендлерам.

Поток: приёмник вебхува → normalize (главный loop, дёшево) → очередь UpdateWorkers
(свой event loop + свой адаптер на воркер — сессии aiohttp не делятся между потоками)
→ хендлер по (platform, kind).

Хендлеры регистрируются на Этапе 4 (`on("telegram","message", fn)`); пока
незарегистрированные события только логируются — сервер обязан оставаться живым.

Для мультитенантности диспетчер может быть создан с tenant-контекстом:
`tenant` — TenantContext; фабрики адаптеров получают его токены/домен.
"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Optional

from aiohttp.web import AppKey

from shop.kit.worker import UpdateWorkers
from shop.messengers.base import NormalizedUpdate
from shop.messengers.max import MaxAdapter, normalize_max_update
from shop.messengers.telegram import TelegramAdapter, normalize_telegram_update
from shop.tenant_runtime import (
    current_tenant,
    reset_current_tenant,
    set_current_tenant,
)

logger = logging.getLogger("shop.dispatcher")

Handler = Callable[[object, NormalizedUpdate], Awaitable[None]]


class Dispatcher:
    def __init__(
        self,
        *,
        telegram_factory: Optional[Callable[[], Any]] = None,
        max_factory: Optional[Callable[[], Any]] = None,
        platforms: Optional[list[str]] = None,
        tenant: Any = None,
    ) -> None:
        self._tenant = tenant
        enabled = set(platforms) if platforms is not None else {"telegram", "max"}
        self._workers: dict[str, UpdateWorkers] = {}
        self._factories: dict[str, Callable[[], Any]] = {}
        if "telegram" in enabled:
            tg_factory = telegram_factory or TelegramAdapter
            self._factories["telegram"] = tg_factory
            self._workers["telegram"] = UpdateWorkers(tg_factory, max_workers=4, max_pending=128)
        if "max" in enabled:
            mx_factory = max_factory or MaxAdapter
            self._factories["max"] = mx_factory
            self._workers["max"] = UpdateWorkers(mx_factory, max_workers=2, max_pending=64)
        self._handlers: dict[tuple[str, str], Handler] = {}

    # --- регистрация ---
    def on(self, platform: str, kind: str, handler: Handler) -> None:
        self._handlers[(platform, kind)] = handler

    def supports(self, platform: str) -> bool:
        return platform in self._workers

    def enabled_platforms(self) -> list[str]:
        return list(self._workers)

    # --- жизненный цикл ---
    def start(self) -> None:
        for w in self._workers.values():
            w.start()

    def stop(self, timeout: float = 5.0) -> None:
        for w in self._workers.values():
            w.stop(timeout=timeout)

    # --- приём из вебхува (главный loop, без I/O) ---
    def submit_telegram(self, raw: dict) -> bool:
        token = set_current_tenant(self._tenant) if self._tenant is not None else None
        try:
            upd = normalize_telegram_update(raw)
        finally:
            if token is not None:
                reset_current_tenant(token)
        return self._submit("telegram", upd)

    def submit_max(self, raw: dict) -> bool:
        token = set_current_tenant(self._tenant) if self._tenant is not None else None
        try:
            upd = normalize_max_update(raw)
        finally:
            if token is not None:
                reset_current_tenant(token)
        return self._submit("max", upd)

    def _submit(self, platform: str, upd: Optional[NormalizedUpdate]) -> bool:
        if upd is None:
            return True   # не наше событие — 200, без повторов
        workers = self._workers.get(platform)
        if workers is None:
            return False
        return workers.submit(self._dispatch, platform, upd, self._tenant)

    # --- исполнение в воркере (свой loop, свой адаптер) ---
    async def _dispatch(self, api, platform: str, upd: NormalizedUpdate, tenant: Any = None) -> None:
        handler = self._handlers.get((platform, upd.kind))
        if handler is None:
            logger.info("нет хендлера %s/%s (чат %s) — пропущено",
                        platform, upd.kind, upd.chat_id)
            return
        token = set_current_tenant(tenant)
        try:
            await handler(api, upd)
        finally:
            reset_current_tenant(token)

    # --- синхронная обработка в текущем loop (durable outbox worker) ---
    async def process_now(self, platform: str, raw: dict) -> bool:
        """Обработать апдейт в ТЕКУЩЕМ loop и дождаться окончания хендлера.

        Нужен outbox-воркеру: событие считается выполненным только после того,
        как бот-хендлер реально отработал; при падении воркера задача остаётся
        в outbox и будет взята повторно. Обычный путь HTTP-вебхука по-прежнему
        использует submit_* и пул потоков.
        """
        if platform not in self._handlers_present(platform):
            return False
        token = set_current_tenant(self._tenant) if self._tenant is not None else None
        api = None
        try:
            upd = normalize_max_update(raw) if platform == "max" else normalize_telegram_update(raw)
            if upd is None:
                return True
            handler = self._handlers.get((platform, upd.kind))
            if handler is None:
                logger.info("нет хендлера %s/%s (чат %s) — пропущено",
                            platform, upd.kind, upd.chat_id)
                return True
            factory = self._factories.get(platform)
            if factory is None:
                return False
            api = factory()
            await handler(api, upd)
            return True
        finally:
            if api is not None:
                close = getattr(api, "close", None)
                if callable(close):
                    try:
                        await close()
                    except Exception:
                        logger.exception("process_now: не удалось закрыть адаптер")
            if token is not None:
                reset_current_tenant(token)

    def _handlers_present(self, platform: str) -> set[str]:
        return {p for p, _k in self._handlers if p == platform}

    # --- односторонняя отправка в loop воркера (уведомление владельцу из HTTP) ---
    def submit_notify(self, platform: str, fn) -> bool:
        """fn(api) будет выполнен в event loop воркера платформы (там живёт адаптер).

        Worker вызывает handler(api, *args) через run_until_complete, поэтому fn —
        обычный вызываемый, получающий адаптер и возвращающий корутину. Это и есть
        безопасный путь отправить сообщение, когда инициатор (HTTP-хенддер
        checkout) сидит в другом loop, чем адаптер.

        Контекст магазина захватывается в момент постановки: глобальный
        dispatcher может использоваться из HTTP-запроса tenant-хоста.
        """
        workers = self._workers.get(platform)
        if workers is None:
            return False
        tenant = self._tenant if self._tenant is not None else current_tenant()
        return workers.submit(self._run_notify, fn, tenant)

    async def _run_notify(self, api, fn, tenant: Any) -> None:
        logger.info("notify: задача взята воркером (платформа=%s)", getattr(api, "platform", "?"))
        token = set_current_tenant(tenant)
        try:
            await fn(api)
            logger.info("notify: задача выполнена (платформа=%s)", getattr(api, "platform", "?"))
        except Exception:
            logger.exception("notify: задача упала (платформа=%s)", getattr(api, "platform", "?"))
            raise
        finally:
            reset_current_tenant(token)


# Ключ приложения для диспетчера. Живёт здесь (а не в main), чтобы и main, и
# api.handlers импортировали его без цикла (main → handlers → dispatcher).
DISPATCHER_KEY: AppKey["Dispatcher"] = AppKey("dispatcher", Dispatcher)  # type: ignore[arg-type]
