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
    photo_tg_file_id: Optional[str] = None,
    photo_max_token: Optional[str] = None,
    photo_platform: Optional[str] = None,
    photo_mid: Optional[str] = None,
    agent_id: Optional[int] = None,
    agent_name: Optional[str] = None,
) -> OrderMessage:
    """Добавить сообщение в чат заказа. Возвращает сохранённый объект (flush).

    Фото передаётся идентификаторами (фото физически в мессенджере): заполняем
    photo_* поля. Сообщение может быть и с текстом, и с фото, и только с фото.
    photo_mid — mid сообщения-носителя в MAX (по нему берётся свежая ссылка).
    """
    msg = OrderMessage(
        order_id=order_id, author=author, text=text or "",
        author_id=author_id, is_system=is_system,
        photo_tg_file_id=photo_tg_file_id, photo_max_token=photo_max_token,
        photo_platform=photo_platform, photo_mid=photo_mid,
        agent_id=agent_id, agent_name=agent_name,
    )
    session.add(msg)
    await session.flush()
    return msg


async def get_message(session: AsyncSession, message_id: int) -> Optional[OrderMessage]:
    """Загрузить сообщение по id (для отдачи фото чата)."""
    return await session.get(OrderMessage, message_id)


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
