"""CLI управляющего контура: миграции, регистрация текущего магазина.

Запуск в контейнере приложения:
  python -m shop.control.cli migrate
  python -m shop.control.cli seed-current-shop
  python -m shop.control.cli list-tenants
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

from dotenv import load_dotenv

from .crypto import SecretBox
from .db import control_database
from .migrate import upgrade_to_head
from .registry import (
    create_tenant,
    get_tenant_bots,
    get_tenant_by_host,
    get_tenant_by_slug,
    list_tenants,
)
from .seed import current_shop_seed
from .settings import platform_domain, platform_master_key


def _cmd_migrate() -> int:
    return 0 if upgrade_to_head() else 1


async def _seed_current_shop() -> int:
    seed = current_shop_seed()
    database = control_database()
    try:
        async with database.session() as session:
            by_slug = await get_tenant_by_slug(session, seed.slug)
            host = f"{seed.subdomain}.{platform_domain()}"
            by_host = await get_tenant_by_host(session, host)
            if by_slug is not None:
                print(f"Магазин уже зарегистрирован: slug={seed.slug}")
                return 0
            if by_host is not None:
                raise RuntimeError(
                    f"host {host} уже занят магазином {by_host.slug}; выберите другой SHOP_SUBDOMAIN"
                )
            tenant = await create_tenant(
                session,
                slug=seed.slug,
                name=seed.name,
                subdomain=seed.subdomain,
                bots=seed.bots,
                features=seed.features,
                meta=seed.meta,
                status=seed.status,
                db_host=seed.db.host,
                db_port=seed.db.port,
                db_name=seed.db.name,
                db_user=seed.db.user,
                db_password=seed.db.password,
                master_key=SecretBox(platform_master_key()),
            )
            print(
                f"Магазин зарегистрирован: slug={tenant.slug}, "
                f"host={host}, ботов={len(seed.bots)}"
            )
            return 0
    finally:
        await database.dispose()


async def _list_tenants() -> int:
    database = control_database()
    try:
        async with database.session() as session:
            tenants = await list_tenants(session)
            if not tenants:
                print("Реестр пуст")
                return 0
            for t in tenants:
                bots = await get_tenant_bots(session, t.id)
                platforms = ",".join(
                    f"{b.platform}{'' if b.enabled else '(off)'}" for b in bots
                )
                print(
                    f"{t.slug} | {t.status} | {t.subdomain} | {t.name} | "
                    f"platforms={platforms or '-'}"
                )
            return 0
    finally:
        await database.dispose()


async def _migrate_tenants() -> int:
    """Накатить tenant-миграции на все активные магазины по одной БД.

    Alembic сам берёт advisory-lock на каждую базу (env.py). При ошибке цикл
    останавливается: следующая база не мигрируется «вслепую».
    """
    from shop.control.runtime import TenantRuntime
    from shop.db.migrate import upgrade_database
    from shop.db.session import Database

    legacy = Database()
    runtime = TenantRuntime(legacy)
    try:
        contexts = await runtime.active_contexts()
        for ctx in contexts:
            print(f"migrate tenant {ctx.slug}...")
            ok = await asyncio.to_thread(upgrade_database, ctx.database.url)
            if not ok:
                print(f"ошибка миграции tenant {ctx.slug}", file=sys.stderr)
                return 1
        print("tenant-миграции применены")
        return 0
    finally:
        await runtime.close()
        await legacy.dispose()


async def _create_admin(args) -> int:
    """Создать/обновить администратора панели. Пароль — из ADMIN_PASSWORD или getpass."""
    import getpass
    import os

    from sqlalchemy import select

    from shop.control.auth import (
        generate_totp_secret,
        hash_password,
        totp_uri,
    )
    from shop.control.crypto import SecretBox
    from shop.control.models import AdminUser, AuditLog
    from shop.control.settings import platform_master_key

    login = (args.login or os.getenv("ADMIN_LOGIN") or "admin").strip() or "admin"
    password = os.getenv("ADMIN_PASSWORD") or ""
    if not password:
        password = getpass.getpass("Пароль администратора: ")
    if len(password) < 8:
        print("Пароль должен быть не короче 8 символов", file=sys.stderr)
        return 1
    secret = (os.getenv("ADMIN_TOTP_SECRET") or "").strip() or generate_totp_secret()
    database = control_database()
    try:
        async with database.session() as session:
            user = await session.scalar(select(AdminUser).where(AdminUser.login == login))
            if user is None:
                user = AdminUser(login=login, password_hash=hash_password(password))
                session.add(user)
            else:
                user.password_hash = hash_password(password)
            user.totp_secret_enc = SecretBox(platform_master_key()).encrypt(secret)
            user.is_active = True
            session.add(AuditLog(
                actor="cli", action="admin.upsert", target=login,
                details={"kind": "password+totp"}, ip=None,
            ))
            await session.flush()
    finally:
        await database.dispose()
    print(f"admin login: {login}")
    print(f"TOTP secret: {secret}")
    print(f"TOTP URI: {totp_uri(login, secret)}")
    print("Пароль не выводится; он взят из ADMIN_PASSWORD или введён вами.")
    return 0


async def _export_tenant(args) -> int:
    from pathlib import Path

    from sqlalchemy import select

    from shop.control.host_agent import host_agent_download_backup
    from shop.control.models import AuditLog, BackupRun
    from shop.control.registry import get_tenant_by_slug

    slug = str(args.slug).strip()
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None:
                print("магазин не найден", file=sys.stderr)
                return 1
            run = await session.scalar(
                select(BackupRun).where(
                    BackupRun.tenant_id == tenant.id, BackupRun.status == "success"
                ).order_by(BackupRun.id.desc())
            )
            if run is None or not run.path:
                print("успешных бэкапов магазина нет", file=sys.stderr)
                return 1
            name = Path(run.path).name
            session.add(AuditLog(
                actor="cli", action="tenant.export", tenant_id=tenant.id,
                target=slug, details={"backup": name}, ip=None,
            ))
    finally:
        await database.dispose()
    output = args.output or f"/tmp/export-{slug}.sql"
    size = await host_agent_download_backup(name, output)
    print(f"export saved: {output} ({size} bytes), backup={name}")
    return 0


async def _restore_tenant(args) -> int:
    from pathlib import Path

    from sqlalchemy import select

    from shop.control.host_agent import host_agent_post
    from shop.control.models import AuditLog, BackupRun
    from shop.control.registry import get_tenant_by_slug

    slug = str(args.slug).strip()
    if str(args.confirm or "").strip() != slug:
        print("для восстановления укажите --confirm <slug>", file=sys.stderr)
        return 2
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None or not tenant.db_name:
                print("магазин или его база не найдены", file=sys.stderr)
                return 1
            name = str(args.backup_name or "").strip()
            if not name:
                run = await session.scalar(
                    select(BackupRun).where(
                        BackupRun.tenant_id == tenant.id, BackupRun.status == "success"
                    ).order_by(BackupRun.id.desc())
                )
                if run is None or not run.path:
                    print("успешных бэкапов магазина нет", file=sys.stderr)
                    return 1
                name = Path(run.path).name
            db_name = tenant.db_name
            tenant_id = tenant.id
    finally:
        await database.dispose()
    result = await host_agent_post(
        "/restore-backup",
        {"database": db_name, "name": name, "confirm": db_name},
        timeout=1800.0,
    )
    async with control_database().session() as session:
        session.add(AuditLog(
            actor="cli", action="tenant.restore", tenant_id=tenant_id,
            target=slug, details={"backup": name}, ip=None,
        ))
    print(f"restore complete: {db_name}, backup={name}, safety={result.get('safety_backup')}")
    return 0


async def _delete_tenant(args) -> int:
    from datetime import datetime, timezone

    from shop.control.crypto import SecretBox
    from shop.control.host_agent import host_agent_post
    from shop.control.models import AuditLog, Tenant, TenantBot
    from shop.control.registry import get_tenant_bots, get_tenant_by_slug, get_tenant_primary_host
    from shop.control.settings import platform_domain, platform_master_key

    slug = str(args.slug).strip()
    if str(args.confirm or "").strip() != slug:
        print("для удаления укажите --confirm <slug>", file=sys.stderr)
        return 2
    if slug == "shop":
        print("рабочий магазин shop защищён от удаления этой командой", file=sys.stderr)
        return 2
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None or not tenant.db_name:
                print("магазин или его база не найдены", file=sys.stderr)
                return 1
            bots = await get_tenant_bots(session, tenant.id)
            hostname = await get_tenant_primary_host(session, tenant.id) or f"{slug}.{platform_domain()}"
            box = SecretBox(platform_master_key())
            bot_configs = [
                (b.platform, box.decrypt(b.token_enc))
                for b in bots if b.enabled
            ]
            db_name, tenant_id = tenant.db_name, tenant.id
            bot_ids = [b.id for b in bots]
    finally:
        await database.dispose()
    # Сначала отключаем вебхуки, затем делаем финальный бэкап и удаляем.
    for platform, token in bot_configs:
        try:
            if platform == "telegram":
                from shop.messengers.telegram import TelegramAdapter
                adapter = TelegramAdapter(token=token)
            else:
                from shop.messengers.max import MaxAdapter
                adapter = MaxAdapter(token=token)
            try:
                await adapter.delete_webhook()
            finally:
                await adapter.close()
        except Exception as exc:  # noqa: BLE001
            print(f"вебхук {platform} не удалён: {type(exc).__name__}", file=sys.stderr)
            return 1
    result = await host_agent_post(
        "/delete-tenant",
        {"database": db_name, "hostname": hostname, "confirm": db_name},
        timeout=1800.0,
    )
    async with control_database().session() as session:
        tenant = await session.get(Tenant, tenant_id)
        if tenant is not None:
            tenant.status = "deleted"
            tenant.suspended_at = datetime.now(timezone.utc)
        for bot_id in bot_ids:
            bot = await session.get(TenantBot, bot_id)
            if bot is not None:
                bot.webhook_status = "deleted"
        session.add(AuditLog(
            actor="cli", action="tenant.delete", tenant_id=tenant_id,
            target=slug, details={"database": db_name, "host": hostname}, ip=None,
        ))
    print(f"deleted: {slug}, database={db_name}, final_backup={result.get('final_backup')}")
    return 0


async def _update_bot_info(args) -> int:
    """Заполнить bot_id/username в реестре и показать текущий вебхук."""
    from shop.control.crypto import SecretBox
    from shop.control.models import AuditLog
    from shop.control.registry import get_tenant_bots, get_tenant_by_slug
    from shop.control.settings import platform_master_key

    slug = str(args.slug).strip()
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None:
                print("магазин не найден", file=sys.stderr)
                return 1
            bots = await get_tenant_bots(session, tenant.id)
            box = SecretBox(platform_master_key())
            updates = []
            for bot in bots:
                if not bot.enabled:
                    continue
                token = box.decrypt(bot.token_enc)
                if bot.platform == "telegram":
                    from shop.messengers.telegram import TelegramAdapter
                    adapter = TelegramAdapter(token=token)
                else:
                    from shop.messengers.max import MaxAdapter
                    adapter = MaxAdapter(token=token)
                try:
                    bot_id, username = await adapter.get_me()
                except Exception as exc:  # noqa: BLE001
                    print(f"{bot.platform}: getMe не удался ({type(exc).__name__})", file=sys.stderr)
                    return 1
                finally:
                    try:
                        await adapter.close()
                    except Exception:  # noqa: BLE001
                        pass
                bot.bot_id = str(bot_id)
                bot.bot_username = username or None
                updates.append((bot.platform, bot.bot_id, bot.bot_username))
                print(f"{bot.platform}: bot_id={bot.bot_id} username={bot.bot_username}")
            session.add(AuditLog(
                actor="cli", action="bot.update_info", tenant_id=tenant.id,
                target=slug, details={"bots": updates}, ip=None,
            ))
    finally:
        await database.dispose()
    return 0


async def _activate_shop(args) -> int:
    """Активировать магазин: ensure-host, вебхуки на hooks.aikeybot.ru/t/<slug>/..."""
    from shop.control.provisioning import ProvisioningError, ProvisioningWorker
    from shop.control.registry import get_tenant_by_slug

    slug = str(args.slug).strip()
    database = control_database()
    try:
        async with database.session() as session:
            tenant = await get_tenant_by_slug(session, slug)
            if tenant is None:
                print("магазин не найден", file=sys.stderr)
                return 1
            tenant_id = tenant.id
    finally:
        await database.dispose()
    worker = ProvisioningWorker()
    try:
        await worker._activate_tenant(tenant_id)
    except ProvisioningError as exc:
        print(f"активация не удалась: {exc}", file=sys.stderr)
        return 1
    print(f"магазин {slug} активирован")
    return 0


async def _backup_now(args) -> int:
    """Поставить внеплановый бэкап (пост-миграционный и т.п.)."""
    from shop.control.backups import BackupScheduler
    from shop.control.db import control_database
    from shop.control.registry import get_tenant_by_slug

    slug = str(args.slug or "").strip()
    key = str(args.key or "").strip() or f"manual:{uuid.uuid4().hex[:8]}"
    database = control_database()
    try:
        async with database.session() as session:
            scheduler = BackupScheduler()
            if slug:
                tenant = await get_tenant_by_slug(session, slug)
                if tenant is None or not tenant.db_name:
                    print("магазин или его база не найдены", file=sys.stderr)
                    return 1
                await scheduler.enqueue_once(
                    session, key, scope="tenant", database=tenant.db_name, tenant_id=tenant.id,
                )
            else:
                from shop.control.backups import _control_database_name

                await scheduler.enqueue_once(
                    session, key, scope="control", database=_control_database_name(),
                )
    finally:
        await database.dispose()
    print(f"бэкап поставлен (ключ: {key})")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="shop.control.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="применить миграции управляющей базы")
    sub.add_parser(
        "seed-current-shop",
        help="зарегистрировать текущий single-tenant магазин из .env",
    )
    sub.add_parser("list-tenants", help="показать магазины в реестре (без секретов)")
    sub.add_parser(
        "migrate-tenants",
        help="накатить tenant-миграции на все активные магазины",
    )
    admin_parser = sub.add_parser(
        "create-admin", help="создать/обновить администратора панели (пароль из ADMIN_PASSWORD)"
    )
    admin_parser.add_argument("--login", default="")
    export_parser = sub.add_parser("export-tenant", help="скачать последний успешный бэкап магазина")
    export_parser.add_argument("--slug", required=True)
    export_parser.add_argument("--output", default="")
    restore_parser = sub.add_parser("restore-tenant", help="восстановить tenant DB из бэкапа")
    restore_parser.add_argument("--slug", required=True)
    restore_parser.add_argument("--backup-name", default="")
    restore_parser.add_argument("--confirm", required=True)
    delete_parser = sub.add_parser("delete-tenant", help="удалить магазин с финальным бэкапом")
    delete_parser.add_argument("--slug", required=True)
    delete_parser.add_argument("--confirm", required=True)
    update_parser = sub.add_parser(
        "update-bot-info", help="записать bot_id/username ботов в реестр"
    )
    update_parser.add_argument("--slug", required=True)
    activate_parser = sub.add_parser(
        "activate-shop", help="активировать магазин (Nginx + вебхуки на hooks)"
    )
    activate_parser.add_argument("--slug", required=True)
    backup_parser = sub.add_parser("backup-now", help="поставить внеплановый бэкап")
    backup_parser.add_argument("--slug", default="")
    backup_parser.add_argument("--key", default="")
    args = parser.parse_args(argv)
    try:
        if args.command == "migrate":
            return _cmd_migrate()
        if args.command == "seed-current-shop":
            return asyncio.run(_seed_current_shop())
        if args.command == "list-tenants":
            return asyncio.run(_list_tenants())
        if args.command == "migrate-tenants":
            return asyncio.run(_migrate_tenants())
        if args.command == "create-admin":
            return asyncio.run(_create_admin(args))
        if args.command == "export-tenant":
            return asyncio.run(_export_tenant(args))
        if args.command == "restore-tenant":
            return asyncio.run(_restore_tenant(args))
        if args.command == "delete-tenant":
            return asyncio.run(_delete_tenant(args))
        if args.command == "update-bot-info":
            return asyncio.run(_update_bot_info(args))
        if args.command == "activate-shop":
            return asyncio.run(_activate_shop(args))
        if args.command == "backup-now":
            return asyncio.run(_backup_now(args))
    except Exception as exc:  # noqa: BLE001 — CLI отдаёт понятную ошибку и код 1
        print(f"Ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
