"""order_messages.photo_mid: mid сообщения-носителя фото в чате (MAX)

Revision ID: 0006_chat_photo_mid
Revises: 0005_media_mid
Create Date: 2026-12-07

Фото в чате заказа хранилось как photo_max_token, но мини-апп не мог получить
по нему ссылку: эндпоинт GET /videos/{token} принимает только видео-токены, а
GET /messages требует mid сообщения. Добавляем колонку photo_mid и заполняем её
при загрузке фото.

Идемпотентно, как 0002–0005: bootstrap 0001 строит схему из метаданных и на
чистой БД сразу создаёт колонку — тогда ALTER пропускается.
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_chat_photo_mid"
down_revision = "0005_media_mid"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"]: c for c in sa.inspect(bind).get_columns("order_messages")}
    if "photo_mid" in cols:
        return  # уже есть (bootstrap создал из метаданных)
    op.add_column(
        "order_messages",
        sa.Column("photo_mid", sa.String(128), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"]: c for c in sa.inspect(bind).get_columns("order_messages")}
    if "photo_mid" not in cols:
        return
    op.drop_column("order_messages", "photo_mid")
