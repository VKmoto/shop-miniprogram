"""Отметки предупреждений по счетам (3 дня / 24 часа до отключения).

Revision ID: 0004_invoice_warnings
Revises: 0003_billing_mode
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_invoice_warnings"
down_revision = "0003_billing_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("invoices")}
    if "warning_3d_at" not in cols:
        op.add_column("invoices", sa.Column("warning_3d_at", sa.DateTime(timezone=True), nullable=True))
    if "warning_24h_at" not in cols:
        op.add_column("invoices", sa.Column("warning_24h_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("invoices")}
    if "warning_24h_at" in cols:
        op.drop_column("invoices", "warning_24h_at")
    if "warning_3d_at" in cols:
        op.drop_column("invoices", "warning_3d_at")
