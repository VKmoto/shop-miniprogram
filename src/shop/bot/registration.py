"""Регистрация хендлеров бота в Dispatcher.

`setup_bot(dispatcher, database)` вешает на обе платформы ("telegram","max")
обработчики событий "started" / "message" / "callback". Диспетчер вызывает
хендлер как `await handler(api, upd)`, поэтому `database` подвязываем через
functools.partial keyword-аргументом — сигнатура для Dispatcher не меняется.

Маршрутизация callback'а:
    upd.is_owner → owner-логика (Одобрить/Отклонить/смена статуса);
    иначе        → buyer-логика (Мои заказы).
"""
from __future__ import annotations

import functools

from shop.bot.buyer_handlers import (
    ACTION_WEBLOGIN,
    handle_buyer_callback,
    handle_message,
    handle_started,
)
from shop.bot.owner_handlers import handle_owner_callback

PLATFORMS = ("telegram", "max")


async def _dispatch_callback(api, upd, *, database) -> None:
    """Единый callback-хендлер: владелец → действия, покупатель → «мои заказы».

    «Войти с компьютера» обрабатываем ДО разделения по роли: кнопка нужна и
    владелице (она тоже заходит в браузер), а owner-ветка про неё не знает —
    раньше нажатие владельца уходило в owner-логику и «визуально не работало».
    """
    action = str((upd.data or {}).get("a") or "")
    if action == ACTION_WEBLOGIN:
        await handle_buyer_callback(api, upd, database=database)
        return
    if upd.is_owner:
        await handle_owner_callback(api, upd, database=database)
    else:
        await handle_buyer_callback(api, upd, database=database)


def setup_bot(dispatcher, database) -> None:
    """Зарегистрировать хендлеры бота. Вызывать ОДИН раз после создания Dispatcher.

    Пример интеграции (main.create_app или сразу после Dispatcher()):
        from shop.bot import setup_bot
        dispatcher = Dispatcher()
        database = Database()
        setup_bot(dispatcher, database)
        # ... app[DISPATCHER_KEY] = dispatcher; app[DB_KEY] = database ...
    """
    for platform in PLATFORMS:
        dispatcher.on(platform, "started", functools.partial(handle_started, database=database))
        dispatcher.on(platform, "message", functools.partial(handle_message, database=database))
        dispatcher.on(platform, "callback", functools.partial(_dispatch_callback, database=database))
