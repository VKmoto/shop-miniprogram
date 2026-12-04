"""init: схема из SQLAlchemy-метаданных (bootstrap)

Revision ID: 0001_init
Revises:
Create Date: 2026-12-04

Первая ревизия строит схему прямо из метаданных (create_all) — так честнее,
чем вручную переписывать 17 таблиц, и она идемпотентна к дрейфу моделей до
первого продакшн-запуска. ВСЕ ПОСЛЕДУЮЩИЕ изменения — инкрементальные
ручные ревизии (или autogenerate против живой БД), этот файл не правим.
downgrade полностью снимает схему (для отката на чистую БД).
"""
from alembic import op

revision = "0001_init"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from shop.db import models

    models.Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    from shop.db import models

    models.Base.metadata.drop_all(op.get_bind())
