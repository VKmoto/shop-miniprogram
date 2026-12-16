"""Окружение Alembic для управляющей базы (control DB).

Отдельный набор миграций: не смешивается с tenant-схемой магазина.
DSN берётся из CONTROL_DATABASE_URL; движок — asyncpg.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[4] / "src"))

from logging.config import fileConfig

from dotenv import load_dotenv

load_dotenv()

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from shop.control import models
from shop.control.settings import control_database_url
from shop.db.session import to_async_url

config_parser = context.config

if config_parser.config_file_name is not None and config_parser.attributes.get(
    "configure_logger", True
):
    fileConfig(config_parser.config_file_name)

target_metadata = models.ControlBase.metadata
config_parser.set_main_option("sqlalchemy.url", to_async_url(control_database_url()))


def do_run_migrations(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    context.configure(
        url=to_async_url(control_database_url()),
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
