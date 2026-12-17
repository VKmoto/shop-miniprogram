"""Расширение ключей дедупликации до VARCHAR(255).

У MAX callback_id длиннее 100 символов, и ключ «webhook:max::callback:<id>»
не влезал в VARCHAR(128) — вставка outbox_events падала с DataError, вебхук
отвечал 500, кнопка «Мои заказы» в MAX молчала (инцидент 2026-12-17).
Вместо укорачивания ключа с хэшем (коллизии) расширяем колонки честно.

Revision ID: 0019_widen_dedupe_keys
Revises: 0018_outbox_webhooks
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "0019_widen_dedupe_keys"
down_revision = "0018_outbox_webhooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "outbox_events" in tables:
        op.alter_column(
            "outbox_events", "dedupe_key",
            existing_type=sa.String(128), type_=sa.String(255),
            existing_nullable=True,
        )
    if "webhook_inbox" in tables:
        op.alter_column(
            "webhook_inbox", "update_key",
            existing_type=sa.String(128), type_=sa.String(255),
            existing_nullable=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "webhook_inbox" in tables:
        op.alter_column(
            "webhook_inbox", "update_key",
            existing_type=sa.String(255), type_=sa.String(128),
            existing_nullable=False,
        )
    if "outbox_events" in tables:
        op.alter_column(
            "outbox_events", "dedupe_key",
            existing_type=sa.String(255), type_=sa.String(128),
            existing_nullable=True,
        )
