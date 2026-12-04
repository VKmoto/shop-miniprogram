"""Диспетчер: нормализация входящих и доставка доменным хендлерам.

Поток: приёмник вебхува → normalize (главный loop, дёшево) → очередь UpdateWorkers
(свой event loop + свой адаптер на воркер — сессии aiohttp не делятся между потоками)
→ хендлер по (platform, kind).

Хендлеры регистрируются на Этапе 4 (`on("telegram","message", fn)`); пока
незарегистрированные события только логируются — сервер обязан оставаться живым.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable, Optional

from aiohttp.web import AppKey

from shop.kit.worker import UpdateWorkers
from shop.messengers.base import NormalizedUpdate
from shop.messengers.max import MaxAdapter, normalize_max_update
from shop.messengers.telegram import TelegramAdapter, normalize_telegram_update

logger = logging.getLogger("shop.dispatcher")

Handler = Callable[[object, NormalizedUpdate], Awaitable[None]]


class Dispatcher:
    def __init__(self) -> None:
        self._workers: dict[str, UpdateWorkers] = {
            "telegram": UpdateWorkers(TelegramAdapter, max_workers=4, max_pending=128),
            "max": UpdateWorkers(MaxAdapter, max_workers=2, max_pending=64),
        }
        self._handlers: dict[tuple[str, str], Handler] = {}

    # --- регистрация ---
    def on(self, platform: str, kind: str, handler: Handler) -> None:
        self._handlers[(platform, kind)] = handler

    # --- жизненный цикл ---
    def start(self) -> None:
        for w in self._workers.values():
            w.start()

    def stop(self, timeout: float = 5.0) -> None:
        for w in self._workers.values():
            w.stop(timeout=timeout)

    # --- приём из вебхува (главный loop, без I/O) ---
    def submit_telegram(self, raw: dict) -> bool:
        return self._submit("telegram", normalize_telegram_update(raw))

    def submit_max(self, raw: dict) -> bool:
        return self._submit("max", normalize_max_update(raw))

    def _submit(self, platform: str, upd: Optional[NormalizedUpdate]) -> bool:
        if upd is None:
            return True   # не наше событие — 200, без повторов
        return self._workers[platform].submit(self._dispatch, platform, upd)

    # --- исполнение в воркере (свой loop, свой адаптер) ---
    async def _dispatch(self, api, platform: str, upd: NormalizedUpdate) -> None:
        handler = self._handlers.get((platform, upd.kind))
        if handler is None:
            logger.info("нет хендлера %s/%s (чат %s) — пропущено",
                        platform, upd.kind, upd.chat_id)
            return
        await handler(api, upd)

    # --- односторонняя отправка в loop воркера (уведомление владельцу из HTTP) ---
    def submit_notify(self, platform: str, fn) -> bool:
        """fn(api) будет выполнен в event loop воркера платформы (там живёт адаптер).

        Worker вызывает handler(api, *args) через run_until_complete, поэтому fn —
        обычный вызываемый, получающий адаптер и возвращающий корутину. Это и есть
        безопасный путь отправить сообщение, когда инициатор (HTTP-хенддер
        checkout) сидит в другом loop, чем адаптер.
        """
        workers = self._workers.get(platform)
        if workers is None:
            return False
        return workers.submit(fn)


# Ключ приложения для диспетчера. Живёт здесь (а не в main), чтобы и main, и
# api.handlers импортировали его без цикла (main → handlers → dispatcher).
DISPATCHER_KEY: AppKey["Dispatcher"] = AppKey("dispatcher", Dispatcher)  # type: ignore[arg-type]
