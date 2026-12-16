"""Outbox и webhook_inbox магазина (этап 3: надёжные фоновые задачи).

Revision ID: 0018_outbox_webhooks
Revises: 0017_merge_heads
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0018_outbox_webhooks"
down_revision = "0017_merge_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "outbox_events" not in tables:
        op.create_table(
            "outbox_events",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                      server_default=sa.text("'{}'::jsonb")),
            sa.Column("dedupe_key", sa.String(128), nullable=True, unique=True),
            sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("5")),
            sa.Column("available_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
            sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
        )
        op.create_index("ix_outbox_status_available", "outbox_events", ["status", "available_at"])
    if "webhook_inbox" not in tables:
        op.create_table(
            "webhook_inbox",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("platform", sa.String(16), nullable=False),
            sa.Column("bot_id", sa.String(64), nullable=False, server_default=sa.text("''")),
            sa.Column("update_key", sa.String(128), nullable=False),
            sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                      server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'received'")),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("outbox_id", sa.BigInteger(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("platform", "bot_id", "update_key", name="uq_webhook_inbox_update"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "webhook_inbox" in tables:
        op.drop_table("webhook_inbox")
    if "outbox_events" in tables:
        op.drop_table("outbox_events")
