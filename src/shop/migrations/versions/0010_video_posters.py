"""Постеры видео: отдельная строка-фото с первым кадром

Revision ID: 0010_video_posters
Revises: 0009_cart_variant_unique
Create Date: 2026-12-11

Мессенджеры сами делают превью видео (Telegram — thumbnail, MAX — thumbnail
в ответе /videos). Храним этот кадр отдельной строкой product_media с флагами:
  is_poster      — это не самостоятельное фото, а обложка видео;
  poster_for_id  — к какому видео-медиа относится кадр.
В галерею постер не попадает, но используется как «первый кадр» в списках.
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_video_posters"
down_revision = "0009_cart_variant_unique"
branch_labels = None
depends_on = None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    cols = _cols(bind, "product_media")
    if "is_poster" not in cols:
        op.add_column(
            "product_media",
            sa.Column("is_poster", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
    if "poster_for_id" not in cols:
        op.add_column("product_media", sa.Column("poster_for_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            "fk_product_media_poster_for", "product_media", "product_media",
            ["poster_for_id"], ["id"], ondelete="CASCADE",
        )
        op.create_index("ix_product_media_poster_for_id", "product_media", ["poster_for_id"])


def downgrade() -> None:
    bind = op.get_bind()
    cols = _cols(bind, "product_media")
    if "poster_for_id" in cols:
        op.drop_column("product_media", "poster_for_id")
    if "is_poster" in cols:
        op.drop_column("product_media", "is_poster")
