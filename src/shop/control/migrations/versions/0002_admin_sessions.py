"""Серверные сессии браузерной панели хостера.

Revision ID: 0002_admin_sessions
Revises: 0001_control_initial
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_admin_sessions"
down_revision = "0001_control_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "admin_sessions" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "admin_sessions",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("user_id", sa.BigInteger(),
                      sa.ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("csrf_token", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.text("now()")),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "admin_sessions" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("admin_sessions")
