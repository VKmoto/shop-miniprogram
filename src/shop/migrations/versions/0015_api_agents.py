"""Агенты API: отдельный субъект доступа (ассистент покупателя/владельца)

Revision ID: 0015_api_agents
Revises: 0014_cart_item_unique
Create Date: 2026-12-11

Агент получает собственный токен (хранится только хеш) и тип
(buyer|owner). Включение типов и режим подтверждения заказа — в админке
(настройка `agents` в таблице settings). Заказ помнит `agent_id`, чтобы
владелица видела, что он создан агентом.
"""
from alembic import op
import sqlalchemy as sa
import logging

revision = "0015_api_agents"
down_revision = "0014_cart_item_unique"
branch_labels = None
depends_on = None

logger = logging.getLogger("shop.db")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if "api_agents" not in tables:
        op.create_table(
            "api_agents",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),  # buyer | owner
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("token_hint", sa.String(16), nullable=False, server_default=""),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_api_agents_kind", "api_agents", ["kind"])

    cols = {c["name"] for c in insp.get_columns("orders")}
    if "agent_id" not in cols:
        op.add_column("orders", sa.Column("agent_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            "fk_orders_agent", "orders", "api_agents", ["agent_id"], ["id"],
            ondelete="SET NULL",
        )
        op.create_index("ix_orders_agent", "orders", ["agent_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("orders")}
    if "agent_id" in cols:
        op.drop_column("orders", "agent_id")
    if "api_agents" in set(insp.get_table_names()):
        op.drop_table("api_agents")
