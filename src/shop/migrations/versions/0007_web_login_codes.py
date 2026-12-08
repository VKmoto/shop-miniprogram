"""web_login_codes: одноразовые коды входа в браузерную версию магазина

Revision ID: 0007_web_login_codes
Revises: 0006_chat_photo_mid
Create Date: 2026-12-08

Telegram Login Widget требует загрузки telegram.org в браузере — в РФ он часто
недоступен, поэтому добавлен запасной вход: бот выдаёт 6-значный код, его вводят
на странице /web. Код живёт 10 минут и одноразовый.

Идемпотентно: bootstrap 0001 строит схему из метаданных и на чистой БД сразу
создаёт таблицу — тогда этот шаг пропускается.
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_web_login_codes"
down_revision = "0006_chat_photo_mid"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "web_login_codes" in tables:
        return  # уже есть (bootstrap создал из метаданных)
    op.create_table(
        "web_login_codes",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("code", sa.String(12), nullable=False),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("platform_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("ix_web_login_codes_code", "web_login_codes", ["code"], unique=True)
    op.create_index("ix_web_login_codes_account_id", "web_login_codes", ["account_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if "web_login_codes" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("web_login_codes")
