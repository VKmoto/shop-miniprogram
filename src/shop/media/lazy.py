"""Ленивые сетевые клиенты для медиа-прокси (создаются в главном loop).

Прокси /media живёт в HTTP-мейн-лупе и needs один долгий aiogram Bot и один
MaxAPI. Создавать Bot сразу в create_app нельзя: конструктор aiogram валидирует
токен, а в тестах (и на стенде без TG) токен фиктивный — падение на старте
недопустимо. Поэтому клиенты поднимаются при ПЕРВОМ реальном запросе медиа.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional


class LazyTGDownload:
    """aiogram Bot «по требованию»: get_file/download_file прокси-совместимы.

    fetch_tg_bytes() вызывает именно bot.get_file / bot.download_file — этот
    класс повторяет контракт и поднимает TelegramAdapter при первом обращении.
    """

    def __init__(self, token: str | None = None, webhook_url: str | None = None) -> None:
        self._adapter: Optional[Any] = None
        self._lock = asyncio.Lock()
        self._token = token
        self._webhook_url = webhook_url

    async def _bot(self) -> Any:
        async with self._lock:
            if self._adapter is None:
                from shop.messengers.telegram import TelegramAdapter
                if self._token or self._webhook_url:
                    self._adapter = TelegramAdapter(
                        token=self._token, webhook_url=self._webhook_url
                    )
                else:
                    self._adapter = TelegramAdapter()
        return self._adapter.bot

    async def get_file(self, file_id: str) -> Any:
        return await (await self._bot()).get_file(file_id)

    async def download_file(self, file_path: str) -> Any:
        return await (await self._bot()).download_file(file_path)

    async def close(self) -> None:
        if self._adapter is not None:
            await self._adapter.close()
            self._adapter = None
