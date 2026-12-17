"""Расширение ключей дедупликации control_outbox/provisioning_jobs до VARCHAR(255).

Синхронно с tenant-миграцией 0019_widen_dedupe_keys: инцидент 2026-12-17
(длинный MAX callback_id не влезал в VARCHAR(128)).

Revision ID: 0006_widen_dedupe_keys
Revises: 0005_bot_webhook_url
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_widen_dedupe_keys"
down_revision = "0005_bot_webhook_url"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table in ("control_outbox", "provisioning_jobs"):
        if table in tables:
            op.alter_column(
                table, "dedupe_key",
                existing_type=sa.String(128), type_=sa.String(255),
                existing_nullable=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table in ("control_outbox", "provisioning_jobs"):
        if table in tables:
            op.alter_column(
                table, "dedupe_key",
                existing_type=sa.String(255), type_=sa.String(128),
                existing_nullable=True,
            )
