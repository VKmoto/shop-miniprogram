"""Коды входа в браузер: выдача, одноразовость, срок жизни (настоящий Postgres)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from shop.db import account_repo
from shop.db.session import Database
from shop.services import web_login
from tests.test_api_integration import TEST_URL, client  # noqa: F401 — фикстура

pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL не задан")


async def _account_id(db: Database, external: str = "77") -> int:
    async with db.session() as s:
        acc = await account_repo.upsert_account(
            s, platform="telegram", external_id=external
        )
        return int(acc.id)


async def test_issue_and_consume_is_one_time(client):
    db = Database(TEST_URL)
    try:
        acc_id = await _account_id(db, "101")
        async with db.session() as s:
            code = await web_login.issue_code(s, acc_id)
        assert len(code) == 6 and code.isdigit()

        async with db.session() as s:
            assert await web_login.consume_code(s, code) == acc_id
        async with db.session() as s:
            assert await web_login.consume_code(s, code) is None  # одноразовый
    finally:
        await db.dispose()


async def test_new_code_cancels_previous(client):
    db = Database(TEST_URL)
    try:
        acc_id = await _account_id(db, "102")
        async with db.session() as s:
            first = await web_login.issue_code(s, acc_id)
        async with db.session() as s:
            second = await web_login.issue_code(s, acc_id)
        assert first != second

        async with db.session() as s:
            assert await web_login.consume_code(s, first) is None   # погашен
        async with db.session() as s:
            assert await web_login.consume_code(s, second) == acc_id
    finally:
        await db.dispose()


async def test_expired_code_rejected(client):
    db = Database(TEST_URL)
    try:
        acc_id = await _account_id(db, "103")
        async with db.session() as s:
            code = await web_login.issue_code(s, acc_id)
            from shop.db.models import WebLoginCode
            from sqlalchemy import update

            await s.execute(
                update(WebLoginCode)
                .where(WebLoginCode.code == code)
                .values(expires_at=datetime.now(timezone.utc)
                        - timedelta(minutes=web_login.CODE_TTL_MIN + 1))
            )
        async with db.session() as s:
            assert await web_login.consume_code(s, code) is None
    finally:
        await db.dispose()


async def test_garbage_code_rejected(client):
    db = Database(TEST_URL)
    try:
        async with db.session() as s:
            assert await web_login.consume_code(s, "") is None
            assert await web_login.consume_code(s, "abcdef") is None
            assert await web_login.consume_code(s, "12345") is None
    finally:
        await db.dispose()
