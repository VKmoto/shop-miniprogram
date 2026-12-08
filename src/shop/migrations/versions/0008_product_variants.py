"""product_variants: фасовки товара (цена/остаток/фото на фасовку)

Revision ID: 0008_product_variants
Revises: 0007_web_login_codes
Create Date: 2026-12-08

Один товар — несколько фасовок («100 г», «1 кг», «250 мл») со своей ценой и
остатком. Покупатель набирает несколько фасовок за один заход, поэтому:
- product_media.variant_id — фото конкретной фасовки (NULL = фото товара);
- cart_items.variant_id — позиция корзины = товар + фасовка;
- order_items.variant_id — ссылка на фасовку в истории (название/цена в снапшотах).

Идемпотентно, как 0002–0007.
"""
from alembic import op
import sqlalchemy as sa

revision = "0008_product_variants"
down_revision = "0007_web_login_codes"
branch_labels = None
depends_on = None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "product_variants" not in tables:
        op.create_table(
            "product_variants",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("product_id", sa.Integer(),
                      sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
            sa.Column("label", sa.String(64), nullable=False),
            sa.Column("price", sa.Numeric(12, 2), nullable=False),
            sa.Column("stock", sa.Integer(), nullable=True),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
        op.create_index("ix_product_variants_product_id", "product_variants", ["product_id"])

    if "variant_id" not in _cols(bind, "product_media"):
        op.add_column("product_media", sa.Column("variant_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            "fk_product_media_variant", "product_media", "product_variants",
            ["variant_id"], ["id"], ondelete="CASCADE",
        )
        op.create_index("ix_product_media_variant_id", "product_media", ["variant_id"])

    if "variant_id" not in _cols(bind, "cart_items"):
        op.add_column("cart_items", sa.Column("variant_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            "fk_cart_items_variant", "cart_items", "product_variants",
            ["variant_id"], ["id"], ondelete="CASCADE",
        )
        op.create_index("ix_cart_items_variant_id", "cart_items", ["variant_id"])

    if "variant_id" not in _cols(bind, "order_items"):
        op.add_column("order_items", sa.Column("variant_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            "fk_order_items_variant", "order_items", "product_variants",
            ["variant_id"], ["id"], ondelete="SET NULL",
        )


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("order_items", "cart_items", "product_media"):
        if "variant_id" in _cols(bind, table):
            op.drop_column(table, "variant_id")
    if "product_variants" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("product_variants")
