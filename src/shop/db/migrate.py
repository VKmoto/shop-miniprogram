"""Применение миграций Alembic из кода приложения.

Зачем: на Amvera контейнер эфемерный, а панель не даёт выполнить `alembic
upgrade` руками. Без этого первая же выкладка на чистую базу даёт пустую схему
и 500 «relation ... does not exist» — именно так и случилось на проде.

Поведение осознанное:
- миграции идемпотентны (Alembic сверяется с alembic_version), при повторном
  старте это просто быстрая проверка;
- ошибка миграции НЕ валит приложение: пишем её в лог и продолжаем, иначе бот
  и вебхуки умрут вместе с базой. API в этом случае и так отдаёт 503.
"""
from __future__ import annotations

import logging
import pathlib

from alembic import command
from alembic.config import Config

logger = logging.getLogger("shop.db")

# src/shop/db/migrate.py -> корень репозитория (там лежат alembic.ini и src/)
_ROOT = pathlib.Path(__file__).resolve().parents[3]


def alembic_config(database_url: str | None = None) -> Config:
    """Конфиг Alembic для запуска из кода (без гашения логгеров приложения)."""
    cfg = Config(str(_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_ROOT / "src" / "shop" / "migrations"))
    # env.py по этому флагу не вызывает fileConfig() и не ломает наши логгеры
    cfg.attributes["configure_logger"] = False
    if database_url:
        cfg.attributes["database_url"] = database_url
    return cfg


def upgrade_to_head() -> bool:
    """Накатывает миграции текущей БД до head. True — успешно, False — была ошибка."""
    try:
        command.upgrade(alembic_config(), "head")
        logger.info("миграции БД: схема обновлена до head")
        return True
    except Exception as exc:  # noqa: BLE001 — приложение обязано подняться
        logger.error("миграции БД не применились: %s: %s", type(exc).__name__, exc)
        return False


def upgrade_database(database_url: str) -> bool:
    """Накатить миграции на конкретную tenant DB (этап 3).

    Advisory-lock и фиксация версии — внутри env.py. Возвращает False при
    ошибке, чтобы вызывающий цикл остановился и не продолжал на следующей БД.
    """
    try:
        command.upgrade(alembic_config(database_url), "head")
        logger.info("миграции tenant DB: схема обновлена до head")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("миграции tenant DB не применились: %s: %s", type(exc).__name__, exc)
        return False
