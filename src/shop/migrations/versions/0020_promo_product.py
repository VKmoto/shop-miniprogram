"""Товарное промо: привязка к товару, блоки, исключения медиа, правка описания.

Revision ID: 0020_promo_product
Revises: 0019_widen_dedupe_keys
Create Date: 2026-12-18

Новые колонки promo_messages:
- product_id — товар, к которому привязано промо (FK products.id, SET NULL:
  удаление товара не роняет промо, оно просто теряет привязку);
- sections — JSONB, включённые блоки сообщения (media/description/phone/link);
- excluded_media_ids — JSONB, id медиа товара, убранных владелицей из промо
  (сами строки product_media НЕ трогаются — товар не страдает);
- description_override — описание, поправленное владелицей для этого промо.

Идемпотентно, как 0004/0019: bootstrap 0001 строит схему из метаданных
(create_all) — на чистой БД колонки уже есть, тогда ALTER пропускается.
"""
from alembic import op
import sqlalchemy as sa

revision = "0020_promo_product"
down_revision = "0019_widen_dedupe_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("promo_messages")}
    if "product_id" not in cols:
        op.add_column(
            "promo_messages",
            sa.Column(
                "product_id", sa.Integer(),
                sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True,
            ),
        )
        op.create_index("ix_promo_messages_product_id", "promo_messages", ["product_id"])
    if "sections" not in cols:
        op.add_column(
            "promo_messages",
            sa.Column("sections", sa.dialects.postgresql.JSONB(), nullable=True),
        )
    if "excluded_media_ids" not in cols:
        op.add_column(
            "promo_messages",
            sa.Column("excluded_media_ids", sa.dialects.postgresql.JSONB(), nullable=True),
        )
    if "description_override" not in cols:
        op.add_column(
            "promo_messages",
            sa.Column("description_override", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("promo_messages")}
    for name in ("description_override", "excluded_media_ids", "sections", "product_id"):
        if name in cols:
            op.drop_column("promo_messages", name)