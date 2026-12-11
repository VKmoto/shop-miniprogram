"""Индекс по дате заказа: список владелицы сортируется по created_at desc

Revision ID: 0011_orders_created_index
Revises: 0010_video_posters
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0011_orders_created_index"
down_revision = "0010_video_posters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    indexes = {i.get("name") for i in sa.inspect(bind).get_indexes("orders")}
    if "ix_orders_created_at" not in indexes:
        op.create_index("ix_orders_created_at", "orders", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {i.get("name") for i in sa.inspect(bind).get_indexes("orders")}
    if "ix_orders_created_at" in indexes:
        op.drop_index("ix_orders_created_at", table_name="orders")
