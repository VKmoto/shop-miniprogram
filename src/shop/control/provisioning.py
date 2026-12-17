"""Provisioning worker магазинов (этап 4, первая часть).

Шаги: проверка токенов ботов → создание отдельной tenant DB/роли → миграции.
После этого задача переходит в `waiting` (ждёт включения мультитенантного
рантайма и финальной активации домена/вебхуков на этапе 7).
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote, urlparse

import asyncpg
import aiohttp
from sqlalchemy import select

from shop import config
from shop.control.crypto import SecretBox
from shop.control.db import control_database
from shop.control.models import ProvisioningJob, Tenant, TenantBot
from shop.control.registry import get_tenant_bots, get_tenant_primary_host
from shop.control.settings import hooks_host, platform_domain, platform_master_key
from shop.db.migrate import upgrade_database

logger = logging.getLogger("shop.provisioning")


class ProvisioningError(RuntimeError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def build_tenant_db_url(host: str, port: int, name: str, user: str, password: str) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(name, safe='')}"
    )


def _admin_dsn() -> str:
    url = (os.getenv("PLATFORM_DB_ADMIN_URL") or "").strip()
    if not url:
        raise ProvisioningError("PLATFORM_DB_ADMIN_URL не задан")
    return (
        url.replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgres://", "postgresql://")
    )


def _admin_parts() -> tuple[str, int, str]:
    parsed = urlparse((os.getenv("PLATFORM_DB_ADMIN_URL") or "").strip())
    if not parsed.hostname:
        raise ProvisioningError("PLATFORM_DB_ADMIN_URL не содержит host")
    return parsed.hostname, parsed.port or 5432, (parsed.path or "/postgres").lstrip("/")


async def validate_bot(platform: str, token: str) -> tuple[str, str]:
    """Проверить токен через getMe. Возвращает (bot_id, username)."""
    if platform == "telegram":
        from shop.messengers.telegram import TelegramAdapter
        adapter = TelegramAdapter(token=token)
    elif platform == "max":
        from shop.messengers.max import MaxAdapter
        adapter = MaxAdapter(token=token)
    else:
        raise ProvisioningError(f"неизвестная платформа {platform}")
    try:
        bot_id, username = await adapter.get_me()
        if not bot_id:
            raise ProvisioningError(f"{platform}: getMe вернул пустой id")
        return str(bot_id), str(username or "")
    except ProvisioningError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProvisioningError(f"{platform}: токен не проверен ({type(exc).__name__})") from exc
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                pass


def _quote_ident(name: str) -> str:
    """Экранировать идентификатор SQL (Postgres: удвоение двойных кавычек)."""
    return '"' + name.replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    """Экранировать строковый литерал SQL (Postgres: удвоение одинарных кавычек)."""
    return "'" + value.replace("'", "''") + "'"


async def _role_is_orphan(conn, db_user: str) -> bool:
    """Роль «осиротевшая», если ей не принадлежит НИ одна база данных.

    такую роль можно безопасно удалить и пересоздать. Если ролью владеет
    хотя бы одна база — это живой объект, трогать нельзя.
    """
    owner = await conn.fetchval(
        "SELECT count(*) FROM pg_database WHERE datdba = ("
        "SELECT oid FROM pg_roles WHERE rolname = $1)",
        db_user,
    )
    return int(owner or 0) == 0


async def _ensure_role(conn, db_user: str, password: str) -> bool:
    """Гарантировать, что роль существует, имеет LOGIN и заданный пароль.

    Возвращает True, если роль была создана этим вызовом (нужно для отката).

    КЛЮЧЕВОЙ момент (проверено эмпирически на PostgreSQL 16): после
    CREATE ROLE создатель автоматически становится ЧЛЕНОМ роли, но право
    SET в неё НЕ получает (pg_has_role(...,'SET') = false). А
    CREATE DATABASE ... OWNER <роль> от не-суперюзера требует именно
    права SET, иначе ошибка «must be able to SET ROLE». Поэтому после
    создания (и при пересоздании осиротевшей роли) ВСЕГДА выполняем
    GRANT <роль> TO current_user — он даёт право SET и база создаётся.
    Проверяем не MEMBER (он и так true), а именно SET.
    """
    admin = await conn.fetchval("SELECT current_user")
    role_exists = await conn.fetchval(
        "SELECT 1 FROM pg_roles WHERE rolname = $1", db_user
    )
    if not role_exists:
        logger.info("создаю роль %s", db_user)
        await conn.execute(
            f"CREATE ROLE {_quote_ident(db_user)} LOGIN "
            f"PASSWORD {_quote_literal(password)}"
        )
        # Право SET: без него CREATE DATABASE ... OWNER упадёт с
        # «must be able to SET ROLE» (членства создателю мало).
        await conn.execute(
            f"GRANT {_quote_ident(db_user)} TO {_quote_ident(admin)}"
        )
        logger.info("роль %s создана, право SET выдано %s", db_user, admin)
        return True

    # Роль уже есть. Проверяем, что она наша: имеем право SET в неё
    # (MEMBER у создателя и так есть, а вот SET даёт только GRANT).
    can_set = await conn.fetchval(
        "SELECT pg_has_role($1, $2, 'SET')", admin, db_user
    )
    if not can_set:
        # Чужая роль с этим именем. Если ей не принадлежит ни одна база —
        # это осиротевший объект от прошлой неудачной попытки: удаляем и
        # пересоздаём, чтобы provisioning прошёл автоматически.
        if await _role_is_orphan(conn, db_user):
            logger.warning(
                "роль %s существует, но не принадлежит %s и не используется "
                "ни одной базой — удаляю как осиротевшую и пересоздаю",
                db_user, admin,
            )
            try:
                await conn.execute(
                    f"DROP ROLE IF EXISTS {_quote_ident(db_user)}"
                )
            except Exception as exc:  # noqa: BLE001
                raise ProvisioningError(
                    f"роль {db_user} чужая и осиротевшая, но удалить её не "
                    f"удалось: {type(exc).__name__}: {exc}"
                ) from exc
            await conn.execute(
                f"CREATE ROLE {_quote_ident(db_user)} LOGIN "
                f"PASSWORD {_quote_literal(password)}"
            )
            # Право SET для создателя — обязательно (см. докстринг).
            await conn.execute(
                f"GRANT {_quote_ident(db_user)} TO {_quote_ident(admin)}"
            )
            logger.info("осиротевшая роль %s пересоздана", db_user)
            return True
        # Роль используется живой базой — трогать нельзя.
        raise ProvisioningError(
            f"роль {db_user} уже существует, но не принадлежит {admin} "
            f"(нет права SET) и используется базой — это чужой объект; "
            f"проверьте, не занят ли slug другим магазином"
        )

    # Наша роль: обновляем пароль и гарантируем LOGIN.
    logger.info("роль %s уже существует — обновляю пароль", db_user)
    await conn.execute(
        f"ALTER ROLE {_quote_ident(db_user)} LOGIN "
        f"PASSWORD {_quote_literal(password)}"
    )
    return False


async def ensure_tenant_database(
    tenant_id: uuid.UUID, box: SecretBox
) -> tuple[str, str]:
    """Создать/проверить роль и БД; вернуть (db_name, db_user).

    Логика (все шаги идемпотентны):
    1. Берём/генерируем db_name/db_user/пароль и сохраняем в реестр.
    2. Роль: создаём с LOGIN+паролём и СРАЗУ выдаём себе членство
       (иначе CREATE DATABASE ... OWNER падает с «must be able to SET ROLE»).
    3. База: создаём с OWNER <роль>; при ошибке — откатываем созданную роль,
       чтобы не оставлять «осиротевших» объектов.
    4. Финальная проверка: база существует и её владелец == db_user.
    """
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await session.get(Tenant, tenant_id)
            if tenant is None:
                raise ProvisioningError("магазин не найден")
            password = ""
            if tenant.db_password_enc:
                password = box.decrypt(tenant.db_password_enc)
            if not (tenant.db_name and tenant.db_user and password):
                suffix = uuid.uuid4().hex[:12]
                tenant.db_name = tenant.db_name or f"shop_{suffix}"
                tenant.db_user = tenant.db_user or f"shop_{suffix}_app"
                password = password or secrets.token_hex(24)
                tenant.db_password_enc = box.encrypt(password)
                host, port, _admin_db = _admin_parts()
                tenant.db_host = tenant.db_host or host
                tenant.db_port = tenant.db_port or port
            db_name, db_user = tenant.db_name, tenant.db_user
    finally:
        await database.dispose()

    conn = await asyncpg.connect(_admin_dsn())
    try:
        # 1. Роль.
        role_created_now = await _ensure_role(conn, db_user, password)

        # 2. База.
        db_exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", db_name
        )
        if not db_exists:
            logger.info("создаю базу %s с владельцем %s", db_name, db_user)
            try:
                await conn.execute(
                    f"CREATE DATABASE {_quote_ident(db_name)} "
                    f"OWNER {_quote_ident(db_user)}"
                )
            except Exception as exc:
                # База не создалась — откатываем только что созданную роль,
                # чтобы не оставлять «осиротевшую» роль без базы.
                logger.error(
                    "не удалось создать базу %s — откатываю роль %s: %s",
                    db_name, db_user, exc,
                )
                if role_created_now:
                    try:
                        await conn.execute(
                            f"DROP ROLE IF EXISTS {_quote_ident(db_user)}"
                        )
                        logger.info("роль %s удалена (откат)", db_user)
                    except Exception as cleanup_exc:  # noqa: BLE001
                        logger.error(
                            "не удалось откатить роль %s: %s", db_user, cleanup_exc
                        )
                        # Не поднимаем — оригинальная ошибка важнее.
                raise ProvisioningError(
                    f"не удалось создать базу {db_name}: {type(exc).__name__}: {exc}"
                ) from exc
        else:
            logger.info("база %s уже существует", db_name)

        # 3. Финальная проверка: владелец базы == db_user.
        owner = await conn.fetchval(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1",
            db_name,
        )
        if owner != db_user:
            logger.warning(
                "владелец базы %s — %s, а не %s — исправляю", db_name, owner, db_user
            )
            await conn.execute(
                f"ALTER DATABASE {_quote_ident(db_name)} "
                f"OWNER TO {_quote_ident(db_user)}"
            )

        logger.info("tenant DB готова: %s (роль %s)", db_name, db_user)
    finally:
        await conn.close()
    return db_name, db_user


async def _update_job(job_id: int, **values: Any) -> None:
    database = control_database()
    try:
        async with database.session() as session:
            job = await session.get(ProvisioningJob, job_id)
            if job is not None:
                for key, value in values.items():
                    setattr(job, key, value)
    finally:
        await database.dispose()


class ProvisioningWorker:
    def __init__(self, *, poll_interval: float = 2.0, max_attempts: int = 5) -> None:
        self.poll_interval = poll_interval
        self.max_attempts = max_attempts

    async def tick(self) -> bool:
        job_id = await self._claim()
        if job_id is None:
            return False
        try:
            await self._run(job_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("provisioning job #%s упал", job_id)
            await self._fail(job_id, str(exc))
        return True

    async def _claim(self) -> Optional[int]:
        database = control_database()
        try:
            async with database.session() as session:
                now = utcnow()
                statuses = ["pending"]
                if config.MULTITENANT_RUNTIME_ENABLED:
                    statuses.append("waiting")
                job = await session.scalar(
                    select(ProvisioningJob)
                    .where(
                        ProvisioningJob.status.in_(statuses),
                        ProvisioningJob.available_at <= now,
                    )
                    .order_by(ProvisioningJob.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if job is None:
                    return None
                if (job.attempts or 0) >= (job.max_attempts or self.max_attempts):
                    job.status = "failed"
                    job.last_error = job.last_error or "превышено число попыток"
                    return None
                job.status = "running"
                job.attempts = (job.attempts or 0) + 1
                job.started_at = now
                job.step = "validate_tokens"
                job.last_error = None
                return int(job.id)
        finally:
            await database.dispose()

    async def _run(self, job_id: int) -> None:
        database = control_database()
        try:
            async with database.session() as session:
                job = await session.get(ProvisioningJob, job_id)
                if job is None:
                    return
                tenant = await session.get(Tenant, job.tenant_id)
                if tenant is None:
                    raise ProvisioningError("магазин не найден")
                if tenant.status not in ("provisioning", "active"):
                    raise ProvisioningError(f"магазин в статусе {tenant.status} — provisioning остановлен")
                tenant_id = tenant.id
                bots = await get_tenant_bots(session, tenant_id)
                box = SecretBox(platform_master_key())
                bot_data = []
                for b in bots:
                    bot_data.append((b.platform, box.decrypt(b.token_enc), int(b.id)))
        finally:
            await database.dispose()

        # 1. Проверка токенов.
        validated: dict[int, tuple[str, str]] = {}
        for platform, token, bot_db_id in bot_data:
            validated[bot_db_id] = await validate_bot(platform, token)
        async with control_database().session() as session:
            for bot_db_id, (bot_id, username) in validated.items():
                bot = await session.get(TenantBot, bot_db_id)
                if bot is not None:
                    bot.bot_id = bot_id
                    bot.bot_username = username or None

        # 2. База/роль.
        await _update_job(job_id, step="database")
        db_box = SecretBox(platform_master_key())
        db_name, db_user = await ensure_tenant_database(tenant_id, db_box)

        # 3. Миграции.
        await _update_job(job_id, step="migrations")
        async with control_database().session() as session:
            tenant = await session.get(Tenant, tenant_id)
            if tenant is None:
                raise ProvisioningError("магазин не найден")
            password = SecretBox(platform_master_key()).decrypt(tenant.db_password_enc or "")
            db_url = build_tenant_db_url(
                tenant.db_host or "postgres", int(tenant.db_port or 5432),
                tenant.db_name or db_name, tenant.db_user or db_user, password,
            )
        ok = await asyncio.to_thread(upgrade_database, db_url)
        if not ok:
            raise ProvisioningError("миграции tenant DB не применились")

        # 4. Финальная активация: только когда мультитенантный рантайм включён.
        if not config.MULTITENANT_RUNTIME_ENABLED:
            await _update_job(
                job_id, status="waiting", step="waiting_runtime",
                last_error="Ожидает включения MULTITENANT_RUNTIME_ENABLED (этап 7)",
            )
            return
        await _update_job(job_id, step="activate")
        await self._activate_tenant(tenant_id)
        await _update_job(
            job_id, status="done", step="done", finished_at=utcnow(), last_error=None
        )

    async def _activate_tenant(self, tenant_id: uuid.UUID) -> None:
        """Домен/сертификат, вебхуки, health-check и перевод магазина в active."""
        from shop.messengers.max import MaxAdapter
        from shop.messengers.telegram import TelegramAdapter
        database = control_database()
        try:
            async with database.session() as session:
                tenant = await session.get(Tenant, tenant_id)
                if tenant is None:
                    raise ProvisioningError("магазин не найден")
                primary_host = await get_tenant_primary_host(session, tenant_id) or (
                    f"{tenant.subdomain}.{platform_domain()}"
                )
                bots = await get_tenant_bots(session, tenant_id)
                box = SecretBox(platform_master_key())
                bot_configs = []
                for bot in bots:
                    if not bot.enabled:
                        continue
                    bot_configs.append({
                        "id": bot.id, "platform": bot.platform,
                        "token": box.decrypt(bot.token_enc),
                        "secret": box.decrypt(bot.webhook_secret_enc or ""),
                    })
                tenant_slug = tenant.slug
        finally:
            await database.dispose()

        agent_url = (os.getenv("HOST_AGENT_URL") or "").rstrip("/")
        agent_token = (os.getenv("HOST_AGENT_TOKEN") or "").strip()
        if not agent_url or not agent_token:
            raise ProvisioningError("HOST_AGENT_URL/HOST_AGENT_TOKEN не заданы")
        timeout = aiohttp.ClientTimeout(total=300)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async def ensure(hostname: str, root_redirect: bool) -> None:
                resp = await client.post(
                    f"{agent_url}/ensure-host",
                    json={"hostname": hostname, "root_redirect": root_redirect},
                    headers={"X-Agent-Token": agent_token},
                )
                data = await resp.json(content_type=None)
                if resp.status != 200 or not data.get("ok"):
                    raise ProvisioningError(
                        f"host-agent не настроил {hostname}: {data.get('error', resp.status)}"
                    )

            await ensure(hooks_host(), False)
            await ensure(primary_host, True)

            webhook_results: list[tuple[int, str]] = []
            registered_urls: list[tuple[int, str]] = []
            for cfg in bot_configs:
                platform = cfg["platform"]
                adapter = (
                    MaxAdapter(token=cfg["token"]) if platform == "max"
                    else TelegramAdapter(token=cfg["token"], webhook_url=f"https://{primary_host}")
                )
                try:
                    url = f"https://{hooks_host()}/t/{tenant_slug}/{platform}"
                    await adapter.register_webhook(url, cfg["secret"])
                    webhook_results.append((int(cfg["id"]), "registered"))
                    registered_urls.append((int(cfg["id"]), url))
                except Exception as exc:  # noqa: BLE001
                    webhook_results.append((int(cfg["id"]), "error"))
                    raise ProvisioningError(f"вебхук {platform} не зарегистрирован: {type(exc).__name__}") from exc
                finally:
                    close = getattr(adapter, "close", None)
                    if callable(close):
                        try:
                            await close()
                        except Exception:  # noqa: BLE001
                            pass

            # Health-check приложения по внутреннему адресу (Host = домен магазина).
            app_url = (os.getenv("SHOP_APP_URL") or "http://shop-app:8080").rstrip("/")
            try:
                async with client.get(f"{app_url}/app/", headers={"Host": primary_host}) as resp:
                    if resp.status != 200:
                        raise ProvisioningError(f"health-check /app/: HTTP {resp.status}")
            except ProvisioningError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ProvisioningError(f"health-check не прошёл: {type(exc).__name__}") from exc

        database = control_database()
        try:
            async with database.session() as session:
                tenant = await session.get(Tenant, tenant_id)
                if tenant is not None:
                    tenant.status = "active"
                    tenant.suspended_at = None
            for bot_db_id, status_value in webhook_results:
                bot = await session.get(TenantBot, bot_db_id)
                if bot is not None:
                    bot.webhook_status = status_value
            for bot_db_id, url in registered_urls:
                bot = await session.get(TenantBot, bot_db_id)
                if bot is not None:
                    bot.webhook_url = url
            from shop.control.models import AuditLog
            session.add(AuditLog(
                actor="worker", action="tenant.provisioned", tenant_id=tenant_id,
                target=tenant_slug, details={"host": primary_host}, ip=None,
            ))
            await session.commit()
        finally:
            await database.dispose()

    async def _fail(self, job_id: int, error: str) -> None:
        database = control_database()
        try:
            async with database.session() as session:
                job = await session.get(ProvisioningJob, job_id)
                if job is None:
                    return
                job.last_error = (error or "ошибка")[:2000]
                if (job.attempts or 0) >= (job.max_attempts or self.max_attempts):
                    job.status = "failed"
                    job.finished_at = utcnow()
                else:
                    job.status = "pending"
                    job.available_at = utcnow() + timedelta(seconds=15 * max(1, job.attempts or 1))
        finally:
            await database.dispose()

    async def run_forever(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("provisioning tick упал")
            await asyncio.sleep(self.poll_interval)
