"""Одноразовые коды входа в браузер (выдаёт бот, вводит человек на /web).

Почему не только Telegram Login Widget: виджет требует загрузки telegram.org в
браузере, а он в РФ часто недоступен. Код приходит в мессенджер (там Telegram
работает) и вводится на странице — вход доступен всем.

Правила:
- код из 6 цифр, живёт CODE_TTL_MIN минут, одноразовый (used=True);
- на аккаунт действует максимум один активный код: новый гасит прежние, чтобы
  старый код, отправленный в чат, не остался рабочим.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import WebLoginCode

CODE_TTL_MIN = 10
CODE_DIGITS = 6


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _gen_code() -> str:
    """Шесть цифр без ведущих нулей-путаницы: 100000..999999."""
    return str(secrets.randbelow(900000) + 100000)


async def issue_code(session: AsyncSession, account_id: int) -> str:
    """Выдать новый код для аккаунта (прежние активные гасятся)."""
    now = _utcnow()
    await session.execute(
        update(WebLoginCode)
        .where(WebLoginCode.account_id == account_id, WebLoginCode.used.is_(False))
        .values(used=True)
    )
    # Уникальность кода в таблице: при редком совпадении пробуем ещё раз.
    for _ in range(5):
        code = _gen_code()
        exists = await session.scalar(
            select(WebLoginCode.id).where(WebLoginCode.code == code).limit(1)
        )
        if exists:
            continue
        row = WebLoginCode(
            code=code,
            account_id=account_id,
            expires_at=now + timedelta(minutes=CODE_TTL_MIN),
        )
        session.add(row)
        await session.flush()
        return code
    raise RuntimeError("не удалось выдать код входа")


async def consume_code(session: AsyncSession, code: str) -> Optional[int]:
    """Проверить и погасить код. Возвращает account_id или None."""
    code = (code or "").strip()
    if not code.isdigit():
        return None
    row = await session.scalar(
        select(WebLoginCode).where(WebLoginCode.code == code).limit(1)
    )
    if row is None or row.used:
        return None
    if row.expires_at <= _utcnow():
        return None
    row.used = True
    await session.flush()
    return int(row.account_id)
