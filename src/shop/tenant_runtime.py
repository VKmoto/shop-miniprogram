"""Tenant-контекст запроса/воркера и доступ к настройкам активного магазина.

Пока мультитенантный рантайм выключен (MULTITENANT_RUNTIME_ENABLED), контекста
нет и все helper-функции возвращают прежние значения из shop.config — это
сохраняет текущий single-tenant магазин без изменений.

При включённом рантайме middleware/воркер кладёт в contextvar TenantContext;
хендлеры читают токены, owner-id, домен, секреты и БД через этот модуль.
"""
from __future__ import annotations

import hashlib
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

from aiohttp.web import AppKey

from shop import config


@dataclass
class TenantContext:
    """Снимок настроек одного магазина для обработки запроса/апдейта."""

    tenant_id: str
    slug: str
    name: str
    primary_host: str
    database: Any
    telegram_token: str = ""
    telegram_owner_id: str = ""
    max_token: str = ""
    max_owner_id: str = ""
    webhook_secrets: dict[str, str] = field(default_factory=dict)
    features: dict[str, Any] = field(default_factory=dict)

    @property
    def webhook_base(self) -> str:
        return f"https://{self.primary_host}".rstrip("/")


_current: ContextVar[Optional[TenantContext]] = ContextVar("shop_tenant", default=None)

# Ключ приложения для TenantRuntime; объявлен здесь, чтобы main/api/webhooks
# могли импортировать его без циклов.
TENANT_RUNTIME_KEY: AppKey[Any] = AppKey("tenant_runtime", object)


def current_tenant() -> Optional[TenantContext]:
    return _current.get()


def set_current_tenant(ctx: Optional[TenantContext]) -> Token:
    return _current.set(ctx)


def reset_current_tenant(token: Token) -> None:
    _current.reset(token)


@asynccontextmanager
async def tenant_scope(ctx: Optional[TenantContext]) -> AsyncIterator[None]:
    token = set_current_tenant(ctx)
    try:
        yield
    finally:
        reset_current_tenant(token)


# ------------------------------------------------------------------ настройки
def tenant_cache_key(prefix: str) -> str:
    """Ключ кэша с tenant-префиксом: одинаковые id в разных магазинах не смешиваются."""
    ctx = current_tenant()
    return f"{ctx.slug}:{prefix}" if ctx is not None else prefix


def telegram_bot_token() -> str:
    ctx = current_tenant()
    return (ctx.telegram_token if ctx is not None else "") or config.TELEGRAM_BOT_TOKEN


def max_bot_token() -> str:
    ctx = current_tenant()
    return (ctx.max_token if ctx is not None else "") or config.MAX_BOT_TOKEN


def _owner_id(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def telegram_owner_id() -> int:
    ctx = current_tenant()
    if ctx is not None:
        return _owner_id(ctx.telegram_owner_id)
    return int(config.TELEGRAM_OWNER_ID or 0)


def max_owner_id() -> int:
    ctx = current_tenant()
    if ctx is not None:
        return _owner_id(ctx.max_owner_id)
    return int(config.MAX_OWNER_ID or 0)


def webhook_url() -> str:
    """Публичный базовый URL мини-аппа магазина (без завершающего слэша)."""
    ctx = current_tenant()
    if ctx is not None:
        return ctx.webhook_base
    return (config.WEBHOOK_URL or "").rstrip("/")


def webhook_secret(platform: str = "") -> str:
    ctx = current_tenant()
    if ctx is not None:
        secret = ctx.webhook_secrets.get(platform, "")
        if not secret:
            # На случай, если платформа не указана, берём первый секрет магазина.
            secret = next(iter(ctx.webhook_secrets.values()), "")
        return secret
    return config.WEBHOOK_SECRET or ""


def feature_enabled(name: str) -> bool:
    ctx = current_tenant()
    if ctx is None:
        return True   # legacy single-tenant: поведение не меняем
    return bool((ctx.features or {}).get(name, False))


def web_login_secret() -> str:
    """Секрет подписи браузерной cookie конкретного магазина (или legacy)."""
    secret = webhook_secret()
    if secret:
        return secret
    token = telegram_bot_token() or max_bot_token() or "shop"
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TenantDatabaseRouter:
    """Прокси для request.app[DB_KEY]: session() идёт в БД активного магазина.

    Вне tenant-контекста (тесты, фоновые задачи текущего магазина) возвращает
    legacy-базу. Так обработчики не нужно переписывать на выбор базы вручную.
    """

    def __init__(self, legacy: Any) -> None:
        self.legacy = legacy

    @asynccontextmanager
    async def session(self) -> AsyncIterator[Any]:
        ctx = current_tenant()
        database = ctx.database if ctx is not None else self.legacy
        async with database.session() as session:
            yield session

    async def dispose(self) -> None:
        await self.legacy.dispose()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.legacy, name)
