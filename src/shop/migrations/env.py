"""Окружение Alembic: URL берём из config (окружение Amvera / .env локально).

Движок — asyncpg (единственный postgres-драйвер в requirements.txt). Alembic
сам по себе синхронный, поэтому используем штатный приём `run_sync`: миграции
выполняются в синхронном контексте поверх асинхронного соединения.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "src"))

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from shop import config
from shop.db import models  # регистрирует все таблицы в metadata
from shop.db.session import to_async_url

config_parser = context.config

# fileConfig() гасит уже настроенные логгеры приложения — при запуске миграций
# ИЗ кода (shop.db.migrate) логирование приложения должно остаться живым.
if config_parser.config_file_name is not None and config_parser.attributes.get(
    "configure_logger", True
):
    fileConfig(config_parser.config_file_name)

target_metadata = models.Base.metadata

# Per-tenant мигратор (этап 3) передаёт URL через attributes["database_url"].
def _database_url() -> str:
    return config_parser.attributes.get("database_url") or config.DATABASE_URL


config_parser.set_main_option("sqlalchemy.url", to_async_url(_database_url()))


def do_run_migrations(connection) -> None:
    from sqlalchemy import text

    # Один миграционный запуск на tenant DB за раз (advisory-lock сессии).
    lock_key = 0x73686F705F6D6967
    connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": lock_key})
    # Advisory lock session-level: коммитим транзакцию от SELECT, чтобы Alembic
    # начал собственную и DDL не откатился при закрытии соединения.
    connection.commit()
    try:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    finally:
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
        connection.commit()


def run_migrations_offline() -> None:
    context.configure(
        url=to_async_url(_database_url()),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config_parser.get_section("alembic"),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
