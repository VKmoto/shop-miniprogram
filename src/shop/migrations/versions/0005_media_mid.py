"""product_media.messenger_mid: mid сообщения мессенджера, где опубликовано медиа

Revision ID: 0005_media_mid
Revises: 0004_promo_cover
Create Date: 2026-12-07

Фото товара, загруженное через MAX, хранилось только как токен. Чтобы показать
его в мини-аппе, прокси ищет свежую ссылку через GET /messages — но для этого
нужен message_id сообщения, в котором фото опубликовано, и его негде было
взять. Добавляем колонку messenger_mid и заполняем её при загрузке.

Идемпотентно, как 0002/0003/0004: bootstrap 0001 строит схему из
SQLAlchemy-метаданных (create_all) и на чистой БД сразу создаёт messenger_mid —
тогда этот ALTER пропускается. Для живой БД, где колонки нет, добавляем здесь.
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_media_mid"
down_revision = "0004_promo_cover"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"]: c for c in sa.inspect(bind).get_columns("product_media")}
    if "messenger_mid" in cols:
        return  # уже есть (bootstrap 0001 создал из метаданных) — ничего не делаем
    op.add_column(
        "product_media",
        sa.Column("messenger_mid", sa.String(128), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"]: c for c in sa.inspect(bind).get_columns("product_media")}
    if "messenger_mid" not in cols:
        return
    op.drop_column("product_media", "messenger_mid")