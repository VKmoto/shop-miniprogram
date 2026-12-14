"""Чат: пометка «сообщение от агента»

Revision ID: 0016_message_agent
Revises: 0015_api_agents
Create Date: 2026-12-12

Покупатель должен видеть, что пишет ассистент, а не человек. Храним id и
отображаемое имя агента прямо в сообщении: имя может измениться, а история
переписки должна остаться читаемой.
"""
from alembic import op
import sqlalchemy as sa
import logging

revision = "0016_message_agent"
down_revision = "0015_api_agents"
branch_labels = None
depends_on = None

logger = logging.getLogger("shop.db")


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("order_messages")}
    if "agent_id" not in cols:
        op.add_column("order_messages", sa.Column("agent_id", sa.BigInteger(), nullable=True))
    if "agent_name" not in cols:
        op.add_column("order_messages", sa.Column("agent_name", sa.String(120), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("order_messages")}
    if "agent_name" in cols:
        op.drop_column("order_messages", "agent_name")
    if "agent_id" in cols:
        op.drop_column("order_messages", "agent_id")
