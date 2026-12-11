"""Атомарная корзина: уникальные ключи позиции + слияние дублей

Revision ID: 0014_cart_item_unique
Revises: 0013_perf_indexes
Create Date: 2026-12-11

Позиция корзины определяется парой (product_id, variant_id), но уникального
ключа в БД не было — дубли предотвращал только код (SELECT → INSERT/UPDATE),
поэтому два одновременных нажатия «в корзину» могли создать две строки или
потерять единицу количества.

Postgres считает NULL-ы разными, поэтому одной уникальности по трём колонкам
мало: делаем два частичных индекса — для товара без фасовки и с фасовкой.
Перед созданием сливаем уже существующие дубли (иначе индекс не создастся).
"""
from alembic import op
import sqlalchemy as sa
import logging

revision = "0014_cart_item_unique"
down_revision = "0013_perf_indexes"
branch_labels = None
depends_on = None

logger = logging.getLogger("shop.db")

MERGE_NULL = """
WITH dup AS (
  SELECT cart_id, product_id, MIN(id) AS keep_id, SUM(qty) AS total
  FROM cart_items WHERE variant_id IS NULL
  GROUP BY cart_id, product_id HAVING COUNT(*) > 1
)
UPDATE cart_items ci SET qty = dup.total
FROM dup WHERE ci.id = dup.keep_id
"""

DELETE_NULL = """
DELETE FROM cart_items ci USING (
  SELECT cart_id, product_id, MIN(id) AS keep_id
  FROM cart_items WHERE variant_id IS NULL
  GROUP BY cart_id, product_id HAVING COUNT(*) > 1
) d WHERE ci.cart_id = d.cart_id AND ci.product_id = d.product_id
  AND ci.variant_id IS NULL AND ci.id <> d.keep_id
"""

MERGE_VARIANT = """
WITH dup AS (
  SELECT cart_id, product_id, variant_id, MIN(id) AS keep_id, SUM(qty) AS total
  FROM cart_items WHERE variant_id IS NOT NULL
  GROUP BY cart_id, product_id, variant_id HAVING COUNT(*) > 1
)
UPDATE cart_items ci SET qty = dup.total
FROM dup WHERE ci.id = dup.keep_id
"""

DELETE_VARIANT = """
DELETE FROM cart_items ci USING (
  SELECT cart_id, product_id, variant_id, MIN(id) AS keep_id
  FROM cart_items WHERE variant_id IS NOT NULL
  GROUP BY cart_id, product_id, variant_id HAVING COUNT(*) > 1
) d WHERE ci.cart_id = d.cart_id AND ci.product_id = d.product_id
  AND ci.variant_id = d.variant_id AND ci.id <> d.keep_id
"""


def upgrade() -> None:
    bind = op.get_bind()
    # 1) сливаем дубли, накопившиеся до этой миграции
    for sql in (MERGE_NULL, DELETE_NULL, MERGE_VARIANT, DELETE_VARIANT):
        try:
            bind.execute(sa.text(sql))
        except Exception as exc:  # noqa: BLE001 — пустая/отсутствующая таблица
            logger.warning("слияние дублей корзины пропущено: %s", exc)

    # 2) частичные уникальные индексы
    for name, predicate in (
        ("uq_cart_items_novariant", "variant_id IS NULL"),
        ("uq_cart_items_variant", "variant_id IS NOT NULL"),
    ):
        try:
            op.execute(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {name} "
                f"ON cart_items (cart_id, product_id, variant_id) WHERE {predicate}"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("уникальный индекс %s не создан: %s", name, exc)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_cart_items_variant")
    op.execute("DROP INDEX IF EXISTS uq_cart_items_novariant")
