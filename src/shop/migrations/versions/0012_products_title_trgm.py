"""Триграммный индекс по названию товара: быстрый поиск ILIKE

Revision ID: 0012_products_title_trgm
Revises: 0011_orders_created_index
Create Date: 2026-12-11

Поиск в каталоге — `title ILIKE '%мёд%'`. Без индекса это полное сканирование.
pg_trgm даёт GIN-индекс, который ускоряет такие запросы на порядки.
Если расширение установить нельзя (нет прав) — просто пропускаем: поиск
продолжит работать, только медленнее.
"""
from alembic import op
import sqlalchemy as sa
import logging

revision = "0012_products_title_trgm"
down_revision = "0011_orders_created_index"
branch_labels = None
depends_on = None

logger = logging.getLogger("shop.db")


def upgrade() -> None:
    bind = op.get_bind()
    try:
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    except Exception as exc:  # noqa: BLE001 — без прав расширение не поставить
        logger.warning("pg_trgm не установлен: %s", exc)
        return
    indexes = {i.get("name") for i in sa.inspect(bind).get_indexes("products")}
    if "ix_products_title_trgm" not in indexes:
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_products_title_trgm "
            "ON products USING gin (title gin_trgm_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {i.get("name") for i in sa.inspect(bind).get_indexes("products")}
    if "ix_products_title_trgm" in indexes:
        op.execute("DROP INDEX IF EXISTS ix_products_title_trgm")
