"""Флаг «Оплачено» у заказа (только для владелицы).

Revision ID: 0015_order_paid
Revises: 0014_cart_item_unique
Create Date: 2026-12-15
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_order_paid"
down_revision = "0014_cart_item_unique"
branch_labels = None
depends_on = None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "paid" not in _cols(bind, "orders"):
        op.add_column(
            "orders",
            sa.Column("paid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "paid" in _cols(bind, "orders"):
        op.drop_column("orders", "paid")
