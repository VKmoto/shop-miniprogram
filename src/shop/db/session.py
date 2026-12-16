"""Async-доступ к Postgres + cooldown при падении (ARCHITECTURE §10).

Почему cooldown: когда база легла (Amvera-аддон перезапускается, сеть села),
сотни параллельных запросов «в стену» только ухудшают картину и спамом валят
лог. Первый же OperationalError помечает базу «лежащей» на 15 с; в это время
`session()` сразу бросает DBUnavailable — мини-апп показывает одну плашку
«сервис недоступен», а не «телепорт» экранов с разными ошибками.
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from sqlalchemy.exc import (
    DisconnectionError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

logger = logging.getLogger("shop.db")


class DBUnavailable(RuntimeError):
    """База лежит — отдаём одну плашку, не «телепорт» экранов."""


def _short(exc: BaseException, limit: int = 300) -> str:
    """Текст ошибки без «шума» SQLAlchemy и без строки подключения (там пароль)."""
    text = str(exc)
    # asyncpg/SQLAlchemy кладут в текст DSN при ошибках соединения — вырезаем.
    for marker in ("postgresql://", "postgres://"):
        pos = text.find(marker)
        if pos != -1:
            end = text.find(" ", pos)
            text = text[:pos] + "<строка подключения>" + text[end if end != -1 else len(text):]
    return " ".join(text.split())[:limit]


def to_async_url(url: str) -> str:
    """postgresql://… → postgresql+asyncpg://… (async-engine требует драйвер)."""
    if url.startswith("postgresql+asyncpg://") or url.startswith("postgres+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://"):]
    raise ValueError(f"непонятная схема DATABASE_URL: {url!r}")


def _is_db_error(exc: BaseException) -> bool:
    """Транзитные ошибки соединения (не логические): по ним включаем cooldown.

    SQLAlchemy оборачивает ошибки запроса в OperationalError/… но СЫРОЕ падение
    соединения (asyncpg на connect) приходит как OSError/ConnectionRefusedError —
    его тоже считаем «база легла». IntegrityError сюда НЕ входит: это логика.
    """
    return isinstance(exc, (OperationalError, InterfaceError, DisconnectionError,
                            SATimeoutError, OSError))


class Database:
    def __init__(self, url: Optional[str] = None, *, cooldown_s: float = 15.0) -> None:
        if url is None:
            # Ленивый импорт: control DB и миграции могут открывать свой DSN
            # без обязательных tenant-переменных (токены, DATABASE_URL).
            from shop import config

            url = config.DATABASE_URL
        self.url = url
        self._cooldown_s = cooldown_s
        # хост/база для понятного лога при отказе (пароль сюда не попадает)
        try:
            from urllib.parse import urlparse

            parsed = urlparse(self.url)
            self._host = parsed.hostname or "?"
            self._database = (parsed.path or "/?").lstrip("/") or "?"
        except Exception:  # noqa: BLE001 — диагностика не должна ломать старт
            self._host, self._database = "?", "?"
        # NullPool — осознанный выбор под «один движок, много event loop'ов».
        # Бот-хендлеры исполняются в пуле потоков UpdateWorkers (у каждого свой
        # asyncio loop), а HTTP-мини-апп — в главном loop. asyncpg-соединение
        # привязано к loop, в котором открыто; обычный пул (QueuePool) передал бы
        # соединение между loop'ами → редкие зависания/падения. NullPool держит
        # соединение ровно на время одной операции и закрывает его, поэтому
        # соединение никогда не пересекает границы loop. При нашем трафике
        # (≤500 товаров, один владелец) стоимость нового TCP-хендшейка незначима.
        self._engine: AsyncEngine = create_async_engine(
            to_async_url(self.url),
            poolclass=NullPool,
            pool_pre_ping=True,
        )
        self._factory = async_sessionmaker(
            self._engine, expire_on_commit=False, class_=AsyncSession
        )
        self._down_until: float = 0.0

    @property
    def is_down(self) -> bool:
        return time.monotonic() < self._down_until

    def mark_down(self) -> None:
        self._down_until = time.monotonic() + self._cooldown_s

    def mark_up(self) -> None:
        self._down_until = 0.0

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Транзакционная сессия: commit на успех, rollback на ошибку.

        Ошибку целостности (IntegrityError) НЕ считаем падением — это логика,
        а не связь. Падение соединения → cooldown + DBUnavailable.
        """
        if self.is_down:
            raise DBUnavailable("база данных временно недоступна")
        async with self._factory() as s:
            try:
                yield s
                await s.commit()
            except Exception as exc:
                # откат не должен затмить исходную ошибку (соединение может быть мертв)
                try:
                    await s.rollback()
                except Exception:
                    pass
                if _is_db_error(exc):
                    self.mark_down()
                    # Без этой строки 503 в мини-аппе необъясним: в лог идёт
                    # только «сервис недоступен». Пишем причину один раз на
                    # срабатывание cooldown — с хостом/базой, но БЕЗ пароля.
                    logger.warning(
                        "БД недоступна: %s: %s (host=%s, db=%s) — пауза %.0f с",
                        type(exc).__name__, _short(exc),
                        self._host, self._database, self._cooldown_s,
                    )
                    raise DBUnavailable("база данных временно недоступна") from exc
                raise

    async def dispose(self) -> None:
        await self._engine.dispose()
