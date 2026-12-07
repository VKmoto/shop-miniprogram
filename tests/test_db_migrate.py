"""Миграции из кода: конфиг Alembic собирается правильно и не глушит логгеры.

Сам `upgrade` требует живой Postgres, поэтому проверяем ровно то, что легко
сломать: путь к каталогу миграций и флаг, из-за которого Alembic перестаёт
перенастраивать логирование приложения.
"""
from __future__ import annotations

import pathlib

from shop.db.migrate import alembic_config


def test_alembic_config_points_to_existing_migrations() -> None:
    cfg = alembic_config()
    location = pathlib.Path(cfg.get_main_option("script_location"))
    assert location.is_dir()
    assert (location / "versions").is_dir()
    # хотя бы одна миграция — иначе накатывать нечего
    assert list((location / "versions").glob("*.py"))


def test_alembic_config_keeps_app_logging() -> None:
    """env.py гасит логгеры через fileConfig — при запуске из кода это запрещено."""
    assert alembic_config().attributes["configure_logger"] is False
