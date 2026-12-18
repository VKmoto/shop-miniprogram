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


def upgrade_all_tenants() -> None:
    """Накатить миграции на ВСЕ активные tenant-базы (и legacy, если есть).

    Вызывается при старте приложения (main), ДО создания app. Все магазины
    платформы должны получать новые фичи и миграции одновременно — это правило,
    зафиксированное в AGENTS.md. Ошибки каждой базы логируются отдельно и не
    валят приложение (как и в upgrade_to_head): бот и вебхуки должны подняться,
    а проблемный магазин.visible в логе и 503 на своём эндпоинте.

    Работает только при заданном CONTROL_DATABASE_URL (иначе tenant-реестр
    недоступен — тогда просто выходим, legacy-миграции уже применены выше).
    """
    import asyncio

    async def _run() -> None:
        from shop.control.runtime import TenantRuntime
        from shop.db.session import Database

        legacy = Database()
        runtime = TenantRuntime(legacy)
        try:
            contexts = await runtime.active_contexts()
            for ctx in contexts:
                url = ctx.database.url
                logger.info("миграции магазина %s…", ctx.slug)
                ok = await asyncio.to_thread(upgrade_database, url)
                if not ok:
                    logger.error(
                        "миграции магазина %s не применились — проверь логи БД",
                        ctx.slug,
                    )
            logger.info("миграции всех магазинов применены")
        finally:
            await runtime.close()
            await legacy.dispose()

    try:
        asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001 — старт не должен падать из-за реестра
        logger.error("миграции магазинов не применились: %s: %s", type(exc).__name__, exc)
