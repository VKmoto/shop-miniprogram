"""product_media.product_id → nullable: обложка промо живёт без товара (SPEC §6.6)

Revision ID: 0004_promo_cover
Revises: 0003_chat_photo
Create Date: 2026-12-05

Обложка промо-сообщения (promo_messages.cover_media_id) ссылается на product_media,
но товара у неё нет. Колонка product_id была NOT NULL → обложку некуда было
записать. Делаем её nullable. Идемпотентно, как 0002/0003: bootstrap 0001 строит
схему из SQLAlchemy-метаданных (create_all) и на чистой БД сразу создаёт product_id
nullable — тогда этот ALTER пропускается. Для живой БД, где колонка накатывалась
NOT NULL, снимаем ограничение здесь.

downgrade возвращает NOT NULL; сначала обнулённые осиротевшие строки (обложки без
товара) удаляем, иначе ALTER не пройдёт на Postgres.
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_promo_cover"
down_revision = "0003_chat_photo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"]: c for c in sa.inspect(bind).get_columns("product_media")}
    if cols.get("product_id", {}).get("nullable", True):
        return  # уже nullable (bootstrap 0001 создал из метаданных) — ничего не делаем
    op.alter_column(
        "product_media", "product_id",
        existing_type=sa.BigInteger(), nullable=True,
    )


def downgrade() -> None:
    bind = op.get_bind()
    # Осиротевшие обложки промо (product_id IS NULL) товару не принадлежат — при
    # возврате NOT NULL их быть не должно.
    bind.execute(sa.text("DELETE FROM product_media WHERE product_id IS NULL"))
    op.alter_column(
        "product_media", "product_id",
        existing_type=sa.BigInteger(), nullable=False,
    )
