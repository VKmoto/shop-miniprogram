"""Бот-слой Telegram/MAX: уведомления владельцу и вход покупателя.

Слой знает только про контракт MessengerAdapter (shop.messengers.base) и про
сервисы/репозитории (shop.services, shop.db). Никакого aiogram / MAX API здесь
нет — за это отвечают адаптеры.

Точка входа для интеграции — `setup_bot(dispatcher, database)` (см. registration.py):
она регистрирует хендлеры "started"/"message"/"callback" для обеих платформ.

Важно про потоки: хендлеры исполняются в пуле потоков UpdateWorkers (у каждого
свой asyncio loop). Поэтому:
- к БД обращаемся ЧЕРЕЗ переданный `database` (NullPool уже настроен — безопасно);
- все `await` завершаем до выхода из хендлера (никаких create_task «в никуда»);
- ORM-объекты не выносим за пределы `async with database.session()` — конвертируем
  в простые строки/dict внутри блока.
"""
from __future__ import annotations

from shop.bot.notify import (
    build_owner_order_buttons,
    build_owner_order_text,
    notify_owner,
    order_snapshot_from_order,
)
from shop.bot.registration import setup_bot

__all__ = [
    "build_owner_order_text",
    "build_owner_order_buttons",
    "order_snapshot_from_order",
    "notify_owner",
    "setup_bot",
]
