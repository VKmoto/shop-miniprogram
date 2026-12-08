"""cart_items: снять уникальность «cart + product» (мешает фасовкам)

Revision ID: 0009_cart_variant_unique
Revises: 0008_product_variants
Create Date: 2026-12-08

Пока у товара была одна цена, позиция корзины была уникальна парой
(cart_id, product_id). С фасовками один товар может лежать в корзине несколько
раз (100 г и 1 кг) — старый UNIQUE не даёт вставить вторую строку.

Удаляем ограничение; дубли предотвращает репозиторий (поиск по паре
«товар + фасовка»), а обычный индекс по (cart_id, product_id) остаётся для
быстрого чтения корзины.
"""
from alembic import op
import sqlalchemy as sa

revision = "0009_cart_variant_unique"
down_revision = "0008_product_variants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    uniques = insp.get_unique_constraints("cart_items")
    names = {u.get("name") for u in uniques}
    if "uq_cart_product" in names:
        op.drop_constraint("uq_cart_product", "cart_items", type_="unique")
    indexes = {i.get("name") for i in insp.get_indexes("cart_items")}
    if "ix_cart_items_cart_product" not in indexes:
        op.create_index("ix_cart_items_cart_product", "cart_items", ["cart_id", "product_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i.get("name") for i in insp.get_indexes("cart_items")}
    if "ix_cart_items_cart_product" in indexes:
        op.drop_index("ix_cart_items_cart_product", table_name="cart_items")
    # ВНИМАНИЕ: обратный путь возможен только если в корзинах нет дублей по
    # товару — иначе Postgres не даст создать UNIQUE.
    uniques = {u.get("name") for u in insp.get_unique_constraints("cart_items")}
    if "uq_cart_product" not in uniques:
        op.create_unique_constraint("uq_cart_product", "cart_items", ["cart_id", "product_id"])
