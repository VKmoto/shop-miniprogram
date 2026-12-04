"""Окружение Alembic: URL берём из config (окружение Amvera / .env локально)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "src"))

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from shop import config
from shop.db import models  # регистрирует все таблицы в metadata

config_parser = context.config
if config_parser.config_file_name is not None:
    fileConfig(config_parser.config_file_name)

target_metadata = models.Base.metadata

config_parser.set_main_option("sqlalchemy.url", config.DATABASE_URL.replace("%", "%%"))


def run_migrations_offline() -> None:
    context.configure(
        url=config.DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config_parser.get_section("alembic"),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
