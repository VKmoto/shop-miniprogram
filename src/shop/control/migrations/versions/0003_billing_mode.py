"""Режим оплаты магазина: бесплатно / помесячно / за год.

Revision ID: 0003_billing_mode
Revises: 0002_admin_sessions
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_billing_mode"
down_revision = "0002_admin_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tenants")}
    if "billing_mode" not in cols:
        op.add_column(
            "tenants",
            sa.Column("billing_mode", sa.String(16), nullable=False, server_default=sa.text("'free'")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("tenants")}
    if "billing_mode" in cols:
        op.drop_column("tenants", "billing_mode")
