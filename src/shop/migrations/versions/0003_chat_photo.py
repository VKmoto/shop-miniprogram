"""order_messages: фото в чате заказа (идентификаторы, без байтов)

Revision ID: 0003_chat_photo
Revises: 0002_order_messages
Create Date: 2026-12-05

Идемпотентна так же, как 0002: bootstrap 0001 строит схему из SQLAlchemy-метаданных
(create_all) и на чистой БД уже создаёт order_messages с новыми колонками — тогда
эти ADD COLUMN пропускаются. Для живой БД, где таблица накатывалась до появления
полей фото, колонки добавляются здесь.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_chat_photo"
down_revision = "0002_order_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = {c["name"] for c in sa.inspect(bind).get_columns("order_messages")}
    if "photo_tg_file_id" not in existing:
        op.add_column("order_messages", sa.Column("photo_tg_file_id", sa.Text(), nullable=True))
    if "photo_max_token" not in existing:
        op.add_column("order_messages", sa.Column("photo_max_token", sa.Text(), nullable=True))
    if "photo_platform" not in existing:
        op.add_column("order_messages", sa.Column("photo_platform", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("order_messages", "photo_platform")
    op.drop_column("order_messages", "photo_max_token")
    op.drop_column("order_messages", "photo_tg_file_id")
