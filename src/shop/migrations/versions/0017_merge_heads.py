"""Слияние двух веток миграций: агентский API и отметка «Оплачено».

Revision ID: 0017_merge_heads
Revises: 0015_order_paid, 0016_message_agent
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "0017_merge_heads"
down_revision = ("0015_order_paid", "0016_message_agent")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
