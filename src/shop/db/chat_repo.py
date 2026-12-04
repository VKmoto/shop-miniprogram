"""Репозиторий чата заказа (продавец↔покупатель внутри мини-аппа).

Паттерн как в других репозиториях: все функции принимают АКТИВНУЮ AsyncSession;
коммитит вызывающий (контекст database.session()). Чтение — только своей сессией.

Диалог привязан к заказу (order_id). Первое сообщение — системная карточка заказа
(is_system=True), которую кладёт сервис при оформлении. Дальше пишут покупатель
(author="buyer") и владелица (author="owner").
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import Order, OrderMessage


async def add_message(
    session: AsyncSession,
    order_id: int,
    *,
    author: str,
    text: str,
    author_id: str = "",
    is_system: bool = False,
) -> OrderMessage:
    """Добавить сообщение в чат заказа. Возвращает сохранённый объект (flush)."""
    msg = OrderMessage(
        order_id=order_id, author=author, text=text or "",
        author_id=author_id, is_system=is_system,
    )
    session.add(msg)
    await session.flush()
    return msg


async def list_messages(session: AsyncSession, order_id: int) -> list[OrderMessage]:
    """Все сообщения чата по порядку (для отрисовки треда в мини-аппе)."""
    stmt = (
        select(OrderMessage)
        .where(OrderMessage.order_id == order_id)
        .order_by(OrderMessage.created_at.asc(), OrderMessage.id.asc())
    )
    return list((await session.scalars(stmt)).all())


async def last_owner_reply_at(session: AsyncSession, order_id: int) -> Optional[datetime]:
    """Время последнего ответа владелицы (author=owner, не системное) — или None.

    Нужен напоминанию «владелица не ответила в чате N часов»: если собственного
    ответа владелицы ещё не было, считаем отсчёт от момента создания заказа.
    """
    stmt = select(func.max(OrderMessage.created_at)).where(
        OrderMessage.order_id == order_id,
        OrderMessage.author == "owner",
        OrderMessage.is_system.is_(False),
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def has_messages(session: AsyncSession, order_id: int) -> bool:
    stmt = select(func.count()).select_from(OrderMessage).where(
        OrderMessage.order_id == order_id
    )
    return bool((await session.execute(stmt)).scalar_one_or_none())


async def last_message(
    session: AsyncSession, order_id: int
) -> Optional[OrderMessage]:
    """Последнее сообщение (для превью «💬 …» в списке заказов)."""
    stmt = (
        select(OrderMessage)
        .where(OrderMessage.order_id == order_id)
        .order_by(OrderMessage.created_at.desc(), OrderMessage.id.desc())
        .limit(1)
    )
    return (await session.scalars(stmt)).first()
