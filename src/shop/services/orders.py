"""Сервис заказов: оформление, переходы статусов, чек-лист, трек, ручной заказ.

Здесь стыкуются домен (domain.orders / domain.cart), репозитории и models.
Правила, заложенные в код:
- цена/название фиксируются СНАПШОТАМИ на момент оформления (SPEC §2.7) — потом
  владелица меняет цену, а в старом заказе остаётся прежняя;
- сумма считается ТОЛЬКО доменом (domain.cart.cart_totals) — нигде float;
- номер заказа = #{год}-{id}, id из bigserial ⇒ уникален без гонок;
- идемпотентность сабмита: attempt_key резервируется в miniapp_attempts, повтор
  того же attempt_id возвращает уже созданный заказ, а не создаёт второй;
- каждый переход пишется в order_status_history (кто/куда/когда) и двигает
  last_activity_at (таймер напоминаний).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from shop.db import account_repo, cart_repo, catalog_repo
from shop.services import chat as chat_svc
from shop.db.models import (
    Cart,
    MiniAppAttempt,
    Order,
    OrderItem,
    OrderItemChecklist,
    OrderStatusHistory,
    PlatformAccount,
    Product,
)
from shop.domain.cart import CartLine, cart_totals
from shop.domain.orders import (
    OrderStatus,
    apply_transition,
)

ATTEMPT_TTL = timedelta(minutes=60)


class OrderError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(dt_timezone.utc)


async def get_order(session: AsyncSession, number: str) -> Optional[Order]:
    """Заказ по номеру. Номер в БД хранится с ведущим «#» («#2026-000001»), но
    compact deep-link из кнопки бота приходит без «#» (startapp=chat-2026-000001),
    а фронт может прислать любой из вариантов — ищем устойчиво по обоим."""
    variants = [number]
    if number.startswith("#"):
        variants.append(number[1:])
    else:
        variants.append(f"#{number}")
    stmt = (
        select(Order)
        .where(Order.number.in_(variants))
        .options(
            selectinload(Order.items).selectinload(OrderItem.checklist),
            selectinload(Order.history),
        )
    )
    return (await session.scalars(stmt)).first()


async def get_order_by_checkout_token(session: AsyncSession, token: str) -> Optional[Order]:
    stmt = select(Order).where(Order.checkout_token == token)
    return (await session.scalars(stmt)).first()


async def list_mine(session: AsyncSession, account_id: int) -> list[Order]:
    stmt = (
        select(Order)
        .where(Order.account_id == account_id)
        .options(
            selectinload(Order.items),
            selectinload(Order.history),
        )
        .order_by(Order.created_at.desc())
    )
    return list((await session.scalars(stmt)).all())


async def list_owner(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    q: Optional[str] = None,
) -> list[Order]:
    stmt = select(Order).options(
        selectinload(Order.items).selectinload(OrderItem.checklist),
        selectinload(Order.history),
    )
    if status:
        stmt = stmt.where(Order.status == status)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            (Order.number.ilike(like))
            | (Order.customer_name.ilike(like))
            | (Order.customer_phone.ilike(like))
        )
    return list((await session.scalars(stmt.order_by(Order.created_at.desc()))).all())


async def _reserve_attempt(session: AsyncSession, attempt_id: str) -> Optional[str]:
    """Резервирует attempt_key. Возвращает номер уже созданного заказа (повтор)
    или None (ключ наш, можно оформлять)."""
    existing = await session.get(MiniAppAttempt, attempt_id)
    if existing is not None:
        return existing.order_number
    session.add(MiniAppAttempt(
        attempt_key=attempt_id, order_number=None, expires_at=_now() + ATTEMPT_TTL
    ))
    await session.flush()
    return None


async def _finish_attempt(session: AsyncSession, attempt_id: str, order_number: str) -> None:
    attempt = await session.get(MiniAppAttempt, attempt_id)
    if attempt is not None:
        attempt.order_number = order_number


async def checkout(
    session: AsyncSession,
    *,
    account: "PlatformAccountLike",
    delivery: dict,
    consent_contact: bool,
    attempt_id: str,
    platform: Optional[str] = None,
    source: str = "miniapp",
) -> Order:
    """Оформить заказ из корзины аккаунта. Идемпотентно по attempt_id.

    Пустая корзина / невалидные позиции — OrderError (домен решит, что именно не так).
    """
    prior = await _reserve_attempt(session, attempt_id)
    if prior is not None:
        order = await get_order(session, prior)
        if order is None:
            raise OrderError("заказ по этому запросу ещё не готов, попробуйте повторить")
        return order

    cart = await cart_repo.get_cart(session, account.id)
    if cart is None or not cart.items:
        raise OrderError("корзина пуста")

    # Собираем строки с актуальными ценами/названиями из каталога.
    lines: list[CartLine] = []
    products: dict[int, Product] = {}
    for item in cart.items:
        product = await catalog_repo.get_product(session, item.product_id)
        if product is None:
            raise OrderError(f"товар {item.product_id} недоступен")
        products[item.product_id] = product
        variant = None
        if item.variant_id:
            from shop.db import variant_repo

            variant = await variant_repo.get_variant(session, item.variant_id)
        if variant is not None:
            lines.append(CartLine(
                product_id=product.id, title=product.title,
                price=Decimal(str(variant.price)), qty=item.qty,
                variant_id=variant.id, variant_label=variant.label,
            ))
        else:
            lines.append(CartLine(
                product_id=product.id, title=product.title,
                price=Decimal(str(product.price)), qty=item.qty,
            ))
    totals = cart_totals(lines)   # бросит CartError при мусоре

    name = (delivery or {}).get("name", "") or getattr(account, "display_name", "") or ""
    order = Order(
        number="tmp",  # финальный ставим после flush (по id)
        person_id=account.person_id,
        account_id=account.id,
        platform=platform or account.platform,
        source=source,
        status=OrderStatus.NEW.value,
        customer_name=name,
        customer_phone=(delivery or {}).get("phone", ""),
        delivery=delivery or {},
        comment=(delivery or {}).get("comment", ""),
        total=totals.total,
        checkout_token=uuid.uuid4().hex,
        last_activity_at=_now(),
    )
    session.add(order)
    await session.flush()                     # получаем order.id → номер

    order.number = f"#{datetime.now(dt_timezone.utc).year}-{order.id:06d}"

    for line in lines:
        # в снапшот названия попадает фасовка: «Шоколад · 1 кг»
        title_snap = f"{line.title} · {line.variant_label}" if line.variant_label else line.title
        oi = OrderItem(
            order_id=order.id, product_id=line.product_id,
            variant_id=line.variant_id,
            title_snap=title_snap, price_snap=line.price, qty=line.qty,
        )
        session.add(oi)
        await session.flush()
        session.add(OrderItemChecklist(order_item_id=oi.id, done=False))

    # начальный переход в history (кто создал — система при оформлении)
    session.add(OrderStatusHistory(
        order_id=order.id, from_status="", to_status=OrderStatus.NEW.value,
        actor="buyer", note="",
    ))

    # контакт: фиксируем согласие сразу (152-ФЗ: только с согласия + после одобрения).
    # ВАЖНО: account может быть detached (пришёл из другой сессии) — правим запись,
    # загруженную В ЭТОЙ сессии, иначе изменение не попадёт в БД.
    if consent_contact:
        acc = await session.get(PlatformAccount, account.id)
        if acc is not None and not acc.contact_shared:
            acc.contact_shared = True

    await cart_repo.clear(session, account.id)
    await _finish_attempt(session, attempt_id, order.number)
    await session.flush()
    final = await get_order(session, order.number)
    # заказ создаётся СРАЗУ с чатом: системная карточка — первое сообщение (владелица).
    await chat_svc.create_order_card(session, final)
    await session.flush()
    return final


async def create_manual_order(
    session: AsyncSession,
    *,
    customer_name: str,
    customer_phone: str,
    platform: str,
    source: str,
    items: list[dict],                 # [{product_id, qty}]
    delivery: Optional[dict] = None,
    note: str = "",
) -> Order:
    """Заказ, принятый владелицей вне мессенджера (телефон/живьём). SPEC §6.5."""
    if not items:
        raise OrderError("нет позиций")
    lines: list[CartLine] = []
    resolved: list[tuple[Product, int]] = []
    for row in items:
        product = await catalog_repo.get_product(session, row["product_id"])
        if product is None:
            raise OrderError(f"товар {row['product_id']} недоступен")
        qty = int(row["qty"])
        resolved.append((product, qty))
        lines.append(CartLine(
            product_id=product.id, title=product.title,
            price=Decimal(str(product.price)), qty=qty,
        ))
    totals = cart_totals(lines)

    order = Order(
        number="tmp",
        person_id=None, account_id=None,
        platform=platform, source=source,
        status=OrderStatus.NEW.value,
        customer_name=customer_name or "",
        customer_phone=customer_phone or "",
        delivery=delivery or {},
        comment=note,
        total=totals.total,
        checkout_token=uuid.uuid4().hex,
        last_activity_at=_now(),
    )
    session.add(order)
    await session.flush()
    order.number = f"#{datetime.now(dt_timezone.utc).year}-{order.id:06d}"
    for product, qty in resolved:
        oi = OrderItem(
            order_id=order.id, product_id=product.id,
            title_snap=product.title, price_snap=Decimal(str(product.price)), qty=qty,
        )
        session.add(oi)
        await session.flush()
        session.add(OrderItemChecklist(order_item_id=oi.id, done=False))
    session.add(OrderStatusHistory(
        order_id=order.id, from_status="", to_status=OrderStatus.NEW.value,
        actor="owner", note="ручной заказ",
    ))
    await session.flush()
    return await get_order(session, order.number)


async def change_status(
    session: AsyncSession,
    order: Order,
    to_status: str,
    *,
    actor: str = "owner",
    note: str = "",
) -> Order:
    """Перевести заказ в to_status по статус-машине. Идемпотентно (повтор= no-op)."""
    try:
        dst = OrderStatus(to_status)
        src = OrderStatus(order.status)
    except ValueError as exc:
        raise OrderError(f"неизвестный статус: {to_status}") from exc

    result = apply_transition(src, dst)   # IllegalTransition на запрещённом переходе
    if not result.changed:
        return order                        # уже в этом статусе — ничего не пишем

    order.status = dst.value
    order.last_activity_at = _now()
    if dst is OrderStatus.APPROVED and order.approved_at is None:
        order.approved_at = _now()
    session.add(OrderStatusHistory(
        order_id=order.id, from_status=src.value, to_status=dst.value,
        actor=actor, note=note,
    ))
    await session.flush()
    return order


async def set_tracking(session: AsyncSession, order: Order, tracking: str) -> Order:
    """Трек-номер: пишет владелица при отправке. Покупатель увидит в мини-аппе."""
    delivery = dict(order.delivery or {})
    delivery["tracking"] = tracking or ""
    order.delivery = delivery
    order.last_activity_at = _now()
    await session.flush()
    return order


async def toggle_checklist(
    session: AsyncSession, order: Order, item_id: int, done: bool
) -> OrderItemChecklist:
    for item in order.items:
        if item.id == item_id:
            entry = item.checklist[0] if item.checklist else OrderItemChecklist(order_item_id=item.id)
            if not item.checklist:
                session.add(entry)
            entry.done = done
            entry.done_at = _now() if done else None
            order.last_activity_at = _now()
            await session.flush()
            return entry
    raise OrderError(f"позиция {item_id} не найдена в заказе")


# Псевдо-тип для аргумента checkout (avoid importing model type cycle in signature).
from shop.db.models import PlatformAccount as PlatformAccountLike  # noqa: E402
