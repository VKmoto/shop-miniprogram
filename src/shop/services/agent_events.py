"""События для внешних агентов (SSE, GET /v1/events).

Шина — в памяти процесса (у нас один инстанс). Агент подписывается на свой
`agent_id`; события кладутся в очередь подписчика. Если подписчиков нет,
событие нигде не хранится (SSE — поток «здесь и сейчас», без истории).
"""
from __future__ import annotations

import asyncio
import itertools
import time
from typing import Any, Optional

from shop.tenant_runtime import tenant_cache_key

_subscribers: dict[str, set[asyncio.Queue]] = {}
_counter = itertools.count(1)


def _key(agent_id: int) -> str:
    return tenant_cache_key(f"agent:{int(agent_id)}")


def subscribe(agent_id: int) -> asyncio.Queue:
    """Подписать соединение агента; вернуть очередь событий."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    _subscribers.setdefault(_key(agent_id), set()).add(queue)
    return queue


def unsubscribe(agent_id: int, queue: asyncio.Queue) -> None:
    key = _key(agent_id)
    subscribers = _subscribers.get(key)
    if not subscribers:
        return
    subscribers.discard(queue)
    if not subscribers:
        _subscribers.pop(key, None)


def publish(agent_id: Optional[int], event: dict[str, Any]) -> None:
    """Опубликовать событие агенту. Без подписчиков — no-op (без утечек)."""
    if not agent_id:
        return
    subscribers = _subscribers.get(_key(agent_id))
    if not subscribers:
        return
    payload = dict(event)
    payload.setdefault("id", next(_counter))
    payload.setdefault("created_at", int(time.time()))
    for queue in list(subscribers):
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            # Медленный клиент: выбрасываем самое старое, чтобы не копить память.
            try:
                queue.get_nowait()
            except Exception:  # noqa: BLE001
                pass
            try:
                queue.put_nowait(payload)
            except Exception:  # noqa: BLE001
                pass


def reset() -> None:
    """Для тестов: очистить всех подписчиков."""
    _subscribers.clear()
