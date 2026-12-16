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
    except Exception as exc:  # noqa: BLE001 — CLI отдаёт понятную ошибку и код 1
        print(f"Ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
