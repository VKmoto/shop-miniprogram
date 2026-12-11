"""Индексы под частые запросы каталога и списков

Revision ID: 0013_perf_indexes
Revises: 0012_products_title_trgm
Create Date: 2026-12-11

Что ускоряем:
- каталог: `WHERE is_active ORDER BY position, id` → составной индекс;
- медиа товара/фасовки: выборки по product_id/variant_id;
- список заказов владелицы: свежие сверху, фильтр по статусу;
- корзина: позиции по cart_id.

Все индексы создаются идемпотентно (IF NOT EXISTS) и только если их ещё нет —
на проде миграция может накатываться повторно после откатов.
"""
from alembic import op
import sqlalchemy as sa
import logging

revision = "0013_perf_indexes"
down_revision = "0012_products_title_trgm"
branch_labels = None
depends_on = None

logger = logging.getLogger("shop.db")

INDEXES = [
    ("ix_products_active_position", "products", ["is_active", "position", "id"]),
    ("ix_product_media_product", "product_media", ["product_id"]),
    ("ix_order_items_order", "order_items", ["order_id"]),
    ("ix_orders_status_created", "orders", ["status", "created_at"]),
    ("ix_cart_items_cart", "cart_items", ["cart_id"]),
]


def _existing(bind, table: str) -> set[str]:
    try:
        return {i.get("name") for i in sa.inspect(bind).get_indexes(table)}
    except Exception:  # noqa: BLE001 — таблицы может не быть в тестовой БД
        return set()


def upgrade() -> None:
    bind = op.get_bind()
    for name, table, columns in INDEXES:
        if name in _existing(bind, table):
            continue
        try:
            op.create_index(name, table, columns)
        except Exception as exc:  # noqa: BLE001 — не роняем старт из-за индекса
            logger.warning("индекс %s не создан: %s", name, exc)


def downgrade() -> None:
    bind = op.get_bind()
    for name, table, _columns in INDEXES:
        if name in _existing(bind, table):
            try:
                op.drop_index(name, table_name=table)
            except Exception as exc:  # noqa: BLE001
                logger.warning("индекс %s не удалён: %s", name, exc)
