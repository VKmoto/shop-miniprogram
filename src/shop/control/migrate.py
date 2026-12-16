"""Применение миграций управляющей базы через Alembic."""
from __future__ import annotations

import logging
import pathlib

from alembic import command
from alembic.config import Config

logger = logging.getLogger("shop.db")

# src/shop/control/migrate.py -> корень репозитория
_ROOT = pathlib.Path(__file__).resolve().parents[3]


def alembic_config() -> Config:
    cfg = Config(str(_ROOT / "alembic_control.ini"))
    cfg.set_main_option(
        "script_location", str(_ROOT / "src" / "shop" / "control" / "migrations")
    )
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_to_head() -> bool:
    """Накатить миграции control DB. True — успешно."""
    try:
        command.upgrade(alembic_config(), "head")
        logger.info("миграции control DB: схема обновлена до head")
        return True
    except Exception as exc:  # noqa: BLE001 — CLI/воркер сообщает понятно
        logger.error("миграции control DB не применились: %s: %s", type(exc).__name__, exc)
        return False
