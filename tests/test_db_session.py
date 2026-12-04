"""Cooldown БД (ARCHITECTURE §10) — проверяется без реальной базы.

Когда база легла, session() должен один раз «нащупать» падение и на N секунд
перестать стучаться в базу, отдавая DBUnavailable. Это не даёт лавине запросов
добить оживающий аддон Amvera и даёт мини-аппу одну аккуратную плашку вместо
«телепорта» экранов.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from shop.db.session import Database, DBUnavailable, to_async_url


def test_to_async_url_variants():
    assert to_async_url("postgresql://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert to_async_url("postgres://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert to_async_url("postgresql+asyncpg://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    with pytest.raises(ValueError):
        to_async_url("mysql://u:p@h/db")


@pytest.mark.asyncio
async def test_cooldown_after_connection_failure():
    bad = Database("postgresql+asyncpg://nobody:nopass@127.0.0.1:1/none", cooldown_s=60.0)
    assert bad.is_down is False
    with pytest.raises(DBUnavailable):
        async with bad.session() as s:
            await s.execute(text("SELECT 1"))
    # после падения — cooldown включён
    assert bad.is_down is True
    # в cooldown не лезем в сеть вообще — мгновенный DBUnavailable
    with pytest.raises(DBUnavailable):
        async with bad.session() as s:
            pass
    await bad.dispose()


@pytest.mark.asyncio
async def test_mark_up_clears_cooldown():
    bad = Database("postgresql://nobody@127.0.0.1:1/none", cooldown_s=60.0)
    bad.mark_down()
    assert bad.is_down is True
    bad.mark_up()
    assert bad.is_down is False
    await bad.dispose()
