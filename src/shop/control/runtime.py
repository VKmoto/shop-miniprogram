"""Мультитенантный рантайм: разрешение магазина, БД, боты и медиа-зависимости.

Включается флагом MULTITENANT_RUNTIME_ENABLED. Пока флаг выключен, приложение
работает в прежнем single-tenant режиме; код ниже не участвует в запросах.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional
from urllib.parse import quote

from aiohttp import web

from shop.api.dispatcher import Dispatcher
from shop.bot import setup_bot
from shop.control.db import control_database
from shop.control.models import Plan
from shop.control.registry import (
    get_tenant_bots,
    get_tenant_by_host,
    get_tenant_by_slug,
    get_tenant_primary_host,
    list_tenants,
)
from shop.control.settings import admin_host, platform_domain, platform_master_key
from shop.control.crypto import SecretBox
from shop.db.session import Database
from shop.media.lazy import LazyTGDownload
from shop.media.proxy import MediaDeps
from shop.messengers.max import MaxAdapter
from shop.messengers.max_client import MaxAPI
from shop.messengers.telegram import TelegramAdapter
from shop.tenant_runtime import (
    TenantContext,
    current_tenant,
    reset_current_tenant,
    set_current_tenant,
)

logger = logging.getLogger("shop.tenant_runtime")

_CACHE_TTL_S = 60.0
_SLUG_PATH_RE = re.compile(r"^/t/([a-z0-9-]+)/")


def _normalize_host(host: str) -> str:
    value = (host or "").split(",", 1)[0].strip().lower()
    if value.startswith("["):
        return value.split("]", 1)[0].lstrip("[")
    return value.split(":", 1)[0]


def _tenant_db_url(*, host: str, port: int, name: str, user: str, password: str) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(name, safe='')}"
    )


class TenantRuntime:
    """Кэш tenant-контекстов, их БД, диспетчеров и медиа-клиентов."""

    def __init__(
        self,
        legacy_database: Database,
        *,
        legacy_slug: str = "shop",
        control_db: Optional[Database] = None,
        master_key: Optional[str] = None,
    ) -> None:
        self.legacy_database = legacy_database
        self.legacy_slug = (legacy_slug or "shop").strip().lower()
        self.control_db = control_db or control_database()
        self.box = SecretBox(master_key or platform_master_key())
        self._by_host: dict[str, tuple[float, TenantContext]] = {}
        self._by_slug: dict[str, tuple[float, TenantContext]] = {}
        self._dispatchers: dict[str, Dispatcher] = {}
        self._media: dict[str, MediaDeps] = {}
        self._closed = False

    # ------------------------------------------------------------------ resolve
    async def resolve_host(self, host: str) -> Optional[TenantContext]:
        normalized = _normalize_host(host)
        if not normalized:
            return None
        hit = self._by_host.get(normalized)
        if hit is not None and hit[0] > time.monotonic():
            return hit[1]
        async with self.control_db.session() as session:
            tenant = await get_tenant_by_host(session, normalized)
            if tenant is None:
                return None
            ctx = await self._context_from_tenant(session, tenant)
        if ctx is None:
            return None
        self._remember(ctx)
        return ctx

    async def resolve_slug(self, slug: str) -> Optional[TenantContext]:
        try:
            value = (slug or "").strip().lower()
            if not value:
                return None
            hit = self._by_slug.get(value)
            if hit is not None and hit[0] > time.monotonic():
                return hit[1]
            async with self.control_db.session() as session:
                tenant = await get_tenant_by_slug(session, value)
                if tenant is None:
                    return None
                ctx = await self._context_from_tenant(session, tenant)
        except ValueError:
            return None
        if ctx is None:
            return None
        self._remember(ctx)
        return ctx

    def _remember(self, ctx: TenantContext) -> None:
        expires = time.monotonic() + _CACHE_TTL_S
        self._by_host[ctx.primary_host] = (expires, ctx)
        self._by_slug[ctx.slug] = (expires, ctx)

    def invalidate(self, slug: str) -> None:
        """Сбросить кэш магазина (контекст, диспетчер, медиа-клиенты).

        Вызывается панелью после изменения ботов: иначе старый диспетчер и
        закешированный контекст продолжали бы работать со старыми токенами до
        истечения TTL кэша (60 с) — а диспетчер и вовсе без срока.
        """
        key = (slug or "").strip().lower()
        if not key:
            return
        self._by_slug.pop(key, None)
        for host in (
            h for h, (_, ctx) in list(self._by_host.items()) if ctx.slug == key
        ):
            self._by_host.pop(host, None)
        dispatcher = self._dispatchers.pop(key, None)
        if dispatcher is not None:
            try:
                dispatcher.stop(timeout=5.0)
            except Exception:  # noqa: BLE001 — остановка не должна ронять панель
                logger.exception("tenant runtime: не удалось остановить диспетчер %s", key)
        self._media.pop(key, None)

    async def active_contexts(self) -> list[TenantContext]:
        """Контексты всех активных магазинов (для worker/scheduler)."""
        out: list[TenantContext] = []
        async with self.control_db.session() as session:
            tenants = await list_tenants(session)
            for tenant in tenants:
                if tenant.status != "active":
                    continue
                cached = self._by_slug.get(tenant.slug)
                if cached is not None and cached[0] > time.monotonic():
                    out.append(cached[1])
                    continue
                try:
                    ctx = await self._context_from_tenant(session, tenant)
                except Exception:  # noqa: BLE001 — один магазин не валит worker
                    logger.exception("tenant runtime: не удалось собрать контекст %s", tenant.slug)
                    continue
                if ctx is not None:
                    self._remember(ctx)
                    out.append(ctx)
        return out

    async def _context_from_tenant(self, session, tenant) -> Optional[TenantContext]:
        # Резолвим active И provisioning: магазин в статусе provisioning должен
        # проходить собственный health-check активации (/app/ с его Host). Без
        # этого новый магазин получал 404 «unknown shop» и никогда не мог стать
        # active (замкнутый круг: active ставится только после health-check).
        # Воркеры/scheduler не затронуты: active_contexts фильтрует по
        # status == "active" сам, до вызова _context_from_tenant.
        # Вебхуки защищены отдельно: _activate_tenant регистрирует их только
        # после успешного health-check и перехода магазина в active.
        if tenant.status not in ("active", "provisioning"):
            return None
        primary_host = await get_tenant_primary_host(session, tenant.id)
        if not primary_host:
            primary_host = f"{tenant.subdomain}.{platform_domain()}"
        bots = await get_tenant_bots(session, tenant.id)
        telegram_token = telegram_owner_id = max_token = max_owner_id = ""
        webhook_secrets: dict[str, str] = {}
        for bot in bots:
            if not bot.enabled:
                continue
            token = self.box.decrypt(bot.token_enc)
            secret = self.box.decrypt(bot.webhook_secret_enc) if bot.webhook_secret_enc else ""
            if bot.platform == "telegram":
                telegram_token = token
                telegram_owner_id = str(bot.owner_id or "")
            elif bot.platform == "max":
                max_token = token
                max_owner_id = str(bot.owner_id or "")
            webhook_secrets[bot.platform] = secret
        features: dict[str, Any] = {}
        if tenant.plan_id:
            plan = await session.get(Plan, tenant.plan_id)
            if plan is not None:
                features.update(plan.features or {})
        features.update(tenant.features or {})

        if tenant.slug == self.legacy_slug:
            database = self.legacy_database
        else:
            if not (tenant.db_name and tenant.db_user and tenant.db_password_enc):
                raise RuntimeError(f"у магазина {tenant.slug} не заполнены параметры tenant DB")
            database = Database(
                _tenant_db_url(
                    host=tenant.db_host or "postgres",
                    port=int(tenant.db_port or 5432),
                    name=tenant.db_name,
                    user=tenant.db_user,
                    password=self.box.decrypt(tenant.db_password_enc),
                )
            )
        return TenantContext(
            tenant_id=str(tenant.id),
            slug=tenant.slug,
            name=tenant.name,
            primary_host=primary_host,
            database=database,
            telegram_token=telegram_token,
            telegram_owner_id=telegram_owner_id,
            max_token=max_token,
            max_owner_id=max_owner_id,
            webhook_secrets=webhook_secrets,
            features=features,
        )

    # ------------------------------------------------------------------ services
    def get_dispatcher(self, ctx: TenantContext) -> Optional[Dispatcher]:
        existing = self._dispatchers.get(ctx.slug)
        if existing is not None:
            return existing
        platforms: list[str] = []
        if ctx.telegram_token:
            platforms.append("telegram")
        if ctx.max_token:
            platforms.append("max")
        if not platforms:
            return None
        dispatcher = Dispatcher(
            platforms=platforms,
            telegram_factory=(
                (lambda: TelegramAdapter(token=ctx.telegram_token, webhook_url=ctx.webhook_base))
                if "telegram" in platforms else None
            ),
            max_factory=(
                (lambda: MaxAdapter(token=ctx.max_token))
                if "max" in platforms else None
            ),
            tenant=ctx,
        )
        setup_bot(dispatcher, ctx.database)
        dispatcher.start()
        self._dispatchers[ctx.slug] = dispatcher
        return dispatcher

    def get_media_deps(self, ctx: TenantContext) -> MediaDeps:
        existing = self._media.get(ctx.slug)
        if existing is not None:
            return existing
        deps = MediaDeps(
            database=ctx.database,
            tg_bot=(
                LazyTGDownload(token=ctx.telegram_token, webhook_url=ctx.webhook_base)
                if ctx.telegram_token else None
            ),
            max_client=(MaxAPI(ctx.max_token) if ctx.max_token else None),
        )
        self._media[ctx.slug] = deps
        return deps

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for dispatcher in self._dispatchers.values():
            try:
                dispatcher.stop()
            except Exception:  # noqa: BLE001
                logger.exception("tenant dispatcher: ошибка остановки")
        self._dispatchers.clear()
        for deps in self._media.values():
            tg = getattr(deps, "tg_bot", None)
            close = getattr(tg, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    logger.exception("tenant media tg: ошибка закрытия")
            mc = getattr(deps, "max_client", None)
            close = getattr(mc, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    logger.exception("tenant media max: ошибка закрытия")
        self._media.clear()
        seen = {id(self.legacy_database)}
        for _expires, ctx in list(self._by_slug.values()):
            db = ctx.database
            if id(db) in seen:
                continue
            seen.add(id(db))
            try:
                await db.dispose()
            except Exception:  # noqa: BLE001
                logger.exception("tenant DB: ошибка закрытия")
        await self.control_db.dispose()

    # ------------------------------------------------------------------ middleware
    def make_middleware(self):
        """aiohttp-middleware; обёрнут в @web.middleware в замыкании."""
        @web.middleware
        async def middleware(request: web.Request, handler):
            return await self._middleware(request, handler)
        return middleware

    async def _middleware(self, request: web.Request, handler) -> web.StreamResponse:
        # Внутренний healthcheck контейнера ходит на / с Host 127.0.0.1.
        # Панель хостера живёт на отдельном admin-хосте и не является tenant-ом.
        if request.path == "/" or _normalize_host(request.host) == admin_host():
            return await handler(request)
        match = _SLUG_PATH_RE.match(request.path)
        ctx: Optional[TenantContext]
        try:
            ctx = await self.resolve_slug(match.group(1)) if match else await self.resolve_host(request.host)
        except Exception:  # noqa: BLE001 — control DB/секреты недоступны
            logger.exception("tenant runtime: не удалось определить магазин для %s", request.host)
            return web.Response(status=503, text="tenant runtime unavailable")
        if ctx is None:
            return web.Response(status=404, text="unknown shop")
        if not ctx.features.get("agent_api", False) and (
            request.path == "/mcp" or request.path.startswith("/v1")
        ):
            return web.json_response(
                {"error": {"code": "feature_disabled", "message": "Агентский API выключен для магазина"}},
                status=403,
            )
        token = set_current_tenant(ctx)
        try:
            return await handler(request)
        finally:
            reset_current_tenant(token)


class MediaDepsRouter:
    """Прокси для app[MEDIA_DEPS_KEY]: выдаёт MediaDeps активного магазина."""

    def __init__(self, runtime: TenantRuntime, legacy: MediaDeps) -> None:
        self.runtime = runtime
        self.legacy = legacy

    def current(self) -> MediaDeps:
        ctx = current_tenant()
        if ctx is None:
            return self.legacy
        return self.runtime.get_media_deps(ctx)


class TenantDispatcherRouter:
    """Прокси для app[DISPATCHER_KEY]: уведомления идут через бота магазина."""

    def __init__(self, runtime: TenantRuntime, legacy: Dispatcher) -> None:
        self.runtime = runtime
        self.legacy = legacy

    def _target(self) -> Optional[Dispatcher]:
        ctx = current_tenant()
        if ctx is not None:
            return self.runtime.get_dispatcher(ctx)
        return self.legacy

    def submit_notify(self, platform: str, fn) -> bool:
        target = self._target()
        if target is None:
            return False
        return target.submit_notify(platform, fn)

    def submit_telegram(self, raw: dict) -> bool:
        target = self._target()
        return bool(target and target.submit_telegram(raw))

    def submit_max(self, raw: dict) -> bool:
        target = self._target()
        return bool(target and target.submit_max(raw))

    def start(self) -> None:
        self.legacy.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.legacy.stop(timeout=timeout)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.legacy, name)
