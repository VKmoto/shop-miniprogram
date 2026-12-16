"""URL вебхука бота (для сверки и отката на этапе 7).

Revision ID: 0005_bot_webhook_url
Revises: 0004_invoice_warnings
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_bot_webhook_url"
down_revision = "0004_invoice_warnings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tenant_bots")}
    if "webhook_url" not in cols:
        op.add_column(
            "tenant_bots", sa.Column("webhook_url", sa.String(255), nullable=True)
        )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tenant_bots")}
    if "webhook_url" in cols:
        op.drop_column("tenant_bots", "webhook_url")
