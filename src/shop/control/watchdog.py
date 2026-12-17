"""Per-tenant watchdog: проверка ботов и вебхуков магазина (этап 7).

Событие `tenant.watchdog` в control_outbox: get_me каждого включённого бота +
идемпотентная переустановка вебхука на hooks.aikeybot.ru/t/<slug>/<platform>.
При сбое — статус `error` у бота и алерт хостеру. Вызывается consumer'ом
control_outbox; постановку событий делает TenantWatchdogScheduler.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from shop.control.db import control_database
from shop.control.models import ControlOutbox, Tenant, TenantBot
from shop.control.registry import get_tenant_bots
from shop.control.settings import hooks_host

logger = logging.getLogger("shop.control_watchdog")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def tenant_watchdog_url(slug: str, platform: str) -> str:
    return f"https://{hooks_host()}/t/{slug}/{platform}"


async def _enqueue_alert(session, *, subject: str, text: str, dedupe_key: str, tenant_id=None) -> None:
    from shop.control.outbox import enqueue_control_event

    await enqueue_control_event(
        session, "alert.email", {"subject": subject, "text": text},
        tenant_id=tenant_id, dedupe_key=dedupe_key,
    )


async def run_tenant_watchdog(event_id: int) -> None:
    """Проверить ботов магазина и переустановить вебхуки; при сбое — алерт."""
    database = control_database()
    try:
        async with database.session() as session:
            event = await session.get(ControlOutbox, event_id)
            if event is None:
                raise RuntimeError("событие tenant.watchdog не найдено")
            tenant_id = event.tenant_id
            tenant = await session.get(Tenant, tenant_id) if tenant_id else None
            if tenant is None:
                raise RuntimeError("магазин события tenant.watchdog не найден")
            if tenant.status != "active":
                logger.info("watchdog: магазин %s не active — пропуск", tenant.slug)
                return
            bots = await get_tenant_bots(session, tenant_id)
            from shop.control.crypto import SecretBox
            from shop.control.settings import platform_master_key
            box = SecretBox(platform_master_key())
            checks = []
            for bot in bots:
                if not bot.enabled:
                    continue
                checks.append({
                    "id": int(bot.id),
                    "platform": bot.platform,
                    "token": box.decrypt(bot.token_enc),
                    "secret": box.decrypt(bot.webhook_secret_enc or ""),
                })
            slug = tenant.slug
    finally:
        await database.dispose()

    problems: list[str] = []
    updates: list[tuple[int, str, Optional[str]]] = []
    for check in checks:
        platform = check["platform"]
        url = tenant_watchdog_url(slug, platform)
        try:
            if platform == "telegram":
                from shop.messengers.telegram import TelegramAdapter
                adapter = TelegramAdapter(token=check["token"])
            else:
                from shop.messengers.max import MaxAdapter
                adapter = MaxAdapter(token=check["token"])
            try:
                me = await adapter.get_me()
                if not me or not me[0]:
                    raise RuntimeError("get_me вернул пустой id")
                await adapter.register_webhook(url, check["secret"])
                updates.append((check["id"], "registered", None))
            finally:
                try:
                    await adapter.close()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {str(exc)[:160]}"
            problems.append(f"{platform}: {detail}")
            updates.append((check["id"], "error", detail[:2000]))

    async with database.session() as session:
        for bot_id, status_value, error in updates:
            bot = await session.get(TenantBot, bot_id)
            if bot is None:
                continue
            bot.webhook_status = status_value
            bot.webhook_last_error = error
        if problems:
            tenant = await session.get(Tenant, tenant_id)
            day = utcnow().strftime("%Y-%m-%d-%H")
            await _enqueue_alert(
                session,
                subject=f"Watchdog: проблемы с ботами магазина {slug if tenant is None else tenant.slug}",
                text=(
                    f"Магазин: {slug if tenant is None else tenant.slug}\n"
                    "Проблемы:\n" + "\n".join(problems) +
                    "\n\nПроверь токен/вебхук в панели: Магазины → Состояние."
                ),
                dedupe_key=f"watchdog-alert:{tenant_id}:{day}",
                tenant_id=tenant_id,
            )
            logger.warning("watchdog %s: %s", slug, problems)
        else:
            logger.info("watchdog %s: все боты здоровы", slug)


class TenantWatchdogScheduler:
    """Раз в интервал ставит tenant.watchdog для каждого активного магазина."""

    def __init__(self, *, interval_s: int = 3600) -> None:
        self.interval_s = interval_s

    async def tick(self, now: Optional[datetime] = None) -> int:
        from shop.control.outbox import enqueue_control_event

        current = now or utcnow()
        bucket = int(current.timestamp() // self.interval_s)
        database = control_database()
        enqueued = 0
        try:
            async with database.session() as session:
                tenants = list((await session.scalars(
                    select(Tenant).where(Tenant.status == "active")
                )).all())
                for tenant in tenants:
                    if await enqueue_control_event(
                        session, "tenant.watchdog", {"slug": tenant.slug},
                        tenant_id=tenant.id,
                        dedupe_key=f"watchdog:{tenant.id}:{bucket}",
                    ):
                        enqueued += 1
        finally:
            await database.dispose()
        return enqueued

    async def run_forever(self) -> None:
        while True:
            try:
                n = await self.tick()
                if n:
                    logger.info("watchdog scheduler: поставлено задач %s", n)
            except Exception:  # noqa: BLE001
                logger.exception("watchdog scheduler tick упал")
            await asyncio.sleep(self.interval_s)
