"""order_messages: чат продавец↔покупатель внутри заказа

Revision ID: 0002_order_messages
Revises: 0001_init
Create Date: 2026-12-04

Инкрементальная ревизия к 0001_init. Идемпотентна: bootstrap 0001 строит схему из
SQLAlchemy-метаданных (create_all) и уже может создать order_messages на чистой БД;
тогда эта ревизия пропускает создание, а не падает на «already exists». Для живой
БД, где 0001 накатывалась ДО появления модели OrderMessage, таблица создаётся здесь.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_order_messages"
down_revision = "0001_init"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("order_messages"):
        return  # уже создана bootstrap'ом 0001 (create_all из метаданных)
    op.create_table(
        "order_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("order_id", sa.BigInteger(),
                  sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author", sa.String(length=16), nullable=False),
        sa.Column("author_id", sa.String(length=64), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_order_messages_order_id", "order_messages", ["order_id"])
    op.create_index("ix_order_messages_created_at", "order_messages", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_order_messages_created_at", table_name="order_messages")
    op.drop_index("ix_order_messages_order_id", table_name="order_messages")
    op.drop_table("order_messages")
