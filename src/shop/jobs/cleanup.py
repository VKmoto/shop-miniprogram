"""Автоочистка истории: удаляет только просроченные ЗАВЕРШЁННЫЕ заказы.

Правило (SPEC §2, AGENTS «удаляем только просроченное»):
- жрём ТОЛЬКО финальные статусы (completed / cancelled) старше RETENTION_DAYS;
- незавершённые (new/approved/assembling/shipped) НЕ трогаем НИКОГДА;
- каскад: у Order relationship'ы items/history — `cascade="all, delete-orphan"`,
  а у OrderItem — checklist; значит `session.delete(order)` (при загруженных
  relationships) сам вычистит order_items, order_status_history и
  order_items_checklist. Подстраховка — тот же каскад продублирован в БД
  (`ondelete="CASCADE"` на внешних ключах), но ORM-каскада нам достаточно.

Разделение для тестов: чистый `expired_orders_stmt` (без БД) + оркестратор
`run_cleanup`.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from shop import config
from shop.db.models import Order, OrderItem
from shop.domain.orders import OrderStatus

logger = logging.getLogger("shop.jobs.cleanup")

# Финальные статусы: заказ «дожит», его можно вычистить по истечении retention.
FINAL_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.COMPLETED, OrderStatus.CANCELLED}
)


def expired_orders_stmt(cutoff: datetime, *,
                        statuses: frozenset[OrderStatus] = FINAL_STATUSES):
    """Чистый `select` заказов в финальных статусах, «мёртвых» cutoff и старше.

    По `created_at` (история живёт от даты создания; last_activity у финального
    заказа всё равно не двигается). Загружаем items+history — ORM-каскад при
    delete обязан увидеть children, иначе delete-orphan не сработает.
    """
    return (
        select(Order)
        .where(Order.status.in_([s.value for s in statuses]))
        .where(Order.created_at < cutoff)
        .options(
            selectinload(Order.items).selectinload(OrderItem.checklist),
            selectinload(Order.history),
        )
    )


async def run_cleanup(database: Any, *, retention_days: Optional[int] = None,
                     now: Optional[datetime] = None) -> dict:
    """Удалить просроченные финальные заказы. Возвращает {"deleted": n}.

    Незавершённые заказы под filter не попадают — их не касаемся.
    """
    days = int(retention_days if retention_days is not None else config.RETENTION_DAYS)
    cutoff = (now or datetime.now(dt_timezone.utc)) - timedelta(days=days)
    deleted = 0
    async with database.session() as session:
        orders = (await session.scalars(expired_orders_stmt(cutoff))).all()
        for order in orders:
            await session.delete(order)   # ORM-каскад: items → checklist, history
            deleted += 1
        await session.flush()
    if deleted:
        logger.info("автоочистка: удалено заказов: %d (retention %d дн.)", deleted, days)
    return {"deleted": deleted}
