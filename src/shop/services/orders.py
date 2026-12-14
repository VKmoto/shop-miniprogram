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

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from shop.db import account_repo, cart_repo, catalog_repo, variant_repo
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


# Правка состава заказа владелицей разрешена только ДО отправки: после отправки
# позиции уже уехали покупателю, а отменённый заказ править бессмысленно.
EDITABLE_STATUSES = ("new", "approved", "assembling")


def _ensure_editable(order: Order) -> None:
    if order.status not in EDITABLE_STATUSES:
        raise OrderError(
            "Править состав можно только до отправки: статус заказа уже «%s»"
            % order.status
        )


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
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Order], int]:
    """Страница заказов для списка владелицы + общее количество.

    Состав заказа (items) НЕ грузим: в списке он не нужен, а для больших заказов
    это были десятки строк на каждый заказ. Полный состав читается только в
    карточке заказа.
    """
    """Заказы для списка владелицы.

    Важно для скорости: историю статусов и чек-листы НЕ грузим — на экране
    списка они не нужны. Чек-лист считаем одним агрегатным запросом и кладём
    числа в атрибуты заказа. Раньше на каждый заказ тянулись все его позиции с
    чек-листом и вся история, из-за этого «Заказы» открывались медленно.
    """
    stmt = select(Order)
    if status:
        stmt = stmt.where(Order.status == status)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            (Order.number.ilike(like))
            | (Order.customer_name.ilike(like))
            | (Order.customer_phone.ilike(like))
        )
    from sqlalchemy import func

    count_stmt = select(func.count(Order.id))
    for cond in stmt.whereclause and [stmt.whereclause] or []:
        count_stmt = count_stmt.where(cond)
    total = int((await session.scalar(count_stmt)) or 0)

    page_stmt = stmt.order_by(Order.created_at.desc()).limit(max(1, limit)).offset(max(0, offset))
    orders = list((await session.scalars(page_stmt)).all())
    if not orders:
        return orders, total

    ids = [o.id for o in orders]
    counts = (await session.execute(
        select(
            OrderItem.order_id,
            func.count(OrderItemChecklist.id),
            func.coalesce(func.sum(case((OrderItemChecklist.done.is_(True), 1), else_=0)), 0),
        )
        .join(OrderItemChecklist, OrderItemChecklist.order_item_id == OrderItem.id)
        .where(OrderItem.order_id.in_(ids))
        .group_by(OrderItem.order_id)
    )).all()
    by_order = {row[0]: (int(row[1] or 0), int(row[2] or 0)) for row in counts}
    for order in orders:
        checklist_total, done = by_order.get(order.id, (0, 0))
        order.checklist_total = checklist_total   # type: ignore[attr-defined]
        order.checklist_done = done               # type: ignore[attr-defined]
    return orders, total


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
    items: list[dict],                 # [{product_id, variant_id?, qty}]
    delivery: Optional[dict] = None,
    note: str = "",
    agent_id: Optional[int] = None,
    attempt_id: Optional[str] = None,
) -> Order:
    """Заказ, принятый вне мини-аппа: вручную владелицей или агентом.

    Поддерживает фасовки (`variant_id`): цена и название берутся из фасовки,
    а в позицию заказа пишется снапшот «Товар (1 кг)» — иначе в чеке не видно,
    что именно купили. С `attempt_id` повторный вызов вернёт тот же заказ.
    """
    if not items:
        raise OrderError("нет позиций")

    if attempt_id:
        prior = await _reserve_attempt(session, attempt_id)
        if prior:
            existing = await get_order(session, prior)
            if existing is not None:
                return existing

    lines: list[CartLine] = []
    resolved: list[tuple[Product, Optional[int], str, Decimal, int]] = []
    for row in items:
        product = await catalog_repo.get_product(session, row["product_id"])
        if product is None:
            raise OrderError(f"товар {row['product_id']} недоступен")
        qty = int(row["qty"])
        if qty < 1:
            raise OrderError("количество должно быть больше нуля")
        variant_id = row.get("variant_id")
        if variant_id:
            variant = await variant_repo.get_variant(session, int(variant_id))
            if variant is None or variant.product_id != product.id:
                raise OrderError(f"фасовка {variant_id} недоступна")
            title = f"{product.title} ({variant.label})"
            price = Decimal(str(variant.price))
        else:
            title = product.title
            price = Decimal(str(product.price))
        resolved.append((product, int(variant_id) if variant_id else None, title, price, qty))
        lines.append(CartLine(
            product_id=product.id, title=title, price=price, qty=qty,
        ))
    totals = cart_totals(lines)

    order = Order(
        number="tmp",
        person_id=None, account_id=None,
        agent_id=agent_id,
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
    for product, variant_id, title, price, qty in resolved:
        oi = OrderItem(
            order_id=order.id, product_id=product.id, variant_id=variant_id,
            title_snap=title, price_snap=price, qty=qty,
        )
        session.add(oi)
        await session.flush()
        session.add(OrderItemChecklist(order_item_id=oi.id, done=False))
    session.add(OrderStatusHistory(
        order_id=order.id, from_status="", to_status=OrderStatus.NEW.value,
        actor="owner" if agent_id is None else "agent",
        note="Ручной заказ" if agent_id is None else "Заказ от агента",
    ))
    await session.flush()
    finished = await get_order(session, order.number)
    if attempt_id:
        # Без этой отметки повтор с тем же ключом создавал второй заказ:
        # _reserve_attempt находил попытку с пустым номером и продолжал оформление.
        await _finish_attempt(session, attempt_id, order.number)
        await session.flush()
    if agent_id:
        from shop.services import agent_events

        agent_events.publish(int(agent_id), {
            "type": "order.created",
            "number": order.number,
            "status": order.status,
            "sandbox": source == "agent_sandbox",
        })
    return finished


async def delete_order(session: AsyncSession, order: Order) -> None:
    """Полное удаление заказа с любой стадии.

    Каскады БД уносят позиции, историю, чек-лист и сообщения чата (у всех
    order_id ON DELETE CASCADE). Удаляем и записи идемпотентности, чтобы ключ
    повторного оформления не «помнил» удалённый номер. Статистика считается
    запросами по таблице orders, поэтому пересчитывается сама.
    """
    number = order.number
    await session.delete(order)
    try:
        from sqlalchemy import delete as sa_delete

        from shop.db.models import MiniAppAttempt

        await session.execute(
            sa_delete(MiniAppAttempt).where(MiniAppAttempt.order_number == number)
        )
    except Exception:  # noqa: BLE001 — попытки не критичны для удаления
        pass
    await session.flush()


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
    if getattr(order, "agent_id", None):
        from shop.services import agent_events

        agent_events.publish(int(order.agent_id), {
            "type": "order.status",
            "number": order.number,
            "from_status": src.value,
            "to_status": dst.value,
            "status": dst.value,
            "actor": actor,
            "note": note,
            "sandbox": getattr(order, "source", "") == "agent_sandbox",
        })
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


# ------------------------------------------------------------------ правка состава
async def _recalc_total(session: AsyncSession, order: Order) -> Decimal:
    """Пересчитать сумму заказа по строкам (цены — снапшоты строк, не каталога)."""
    rows = await session.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id)
    )
    total = Decimal("0.00")
    for item in rows.all():
        total += Decimal(str(item.price_snap)) * int(item.qty)
    order.total = total
    order.last_activity_at = _now()
    return total


def _line_title(item: OrderItem) -> str:
    return item.title_snap or "позиция"


def _money_text(value) -> str:
    return f"{Decimal(str(value)):.2f}"


async def add_order_item(
    session: AsyncSession,
    order: Order,
    *,
    product_id: int,
    variant_id: Optional[int] = None,
    qty: int = 1,
) -> OrderItem:
    """Добавить позицию в существующий заказ (или увеличить количество такой же).

    Цена берётся текущая (по фасовке, если она указана) и фиксируется в строке —
    если владелица потом поменяет цену в каталоге, старые заказы это не заденет.
    """
    _ensure_editable(order)
    if qty < 1:
        raise OrderError("количество должно быть больше нуля")
    product = await catalog_repo.get_product(session, product_id)
    if product is None:
        raise OrderError(f"товар {product_id} не найден")

    variant = None
    if variant_id:
        from shop.db import variant_repo

        variant = await variant_repo.get_variant(session, variant_id)
        if variant is None or variant.product_id != product.id:
            raise OrderError("фасовка не найдена у этого товара")

    title = product.title
    price = Decimal(str(product.price))
    if variant is not None:
        title = f"{product.title} · {variant.label}"
        price = Decimal(str(variant.price))

    # такая же строка уже есть (тот же товар и фасовка) — увеличиваем количество
    for item in order.items:
        if item.product_id == product.id and (item.variant_id or None) == (variant_id or None):
            item.qty = int(item.qty) + qty
            await _recalc_total(session, order)
            await _note_change(session, order, f"добавлено: {_line_title(item)} × {qty}")
            await session.flush()
            return item

    item = OrderItem(
        order_id=order.id, product_id=product.id, variant_id=variant_id,
        title_snap=title, price_snap=price, qty=qty,
    )
    session.add(item)
    await session.flush()
    session.add(OrderItemChecklist(order_item_id=item.id, done=False))
    await _recalc_total(session, order)
    await _note_change(session, order, f"добавлено: {title} × {qty}")
    await session.flush()
    return item


async def set_order_item_qty(
    session: AsyncSession, order: Order, item_id: int, qty: int
) -> None:
    """Изменить количество строки; qty <= 0 — убрать строку."""
    _ensure_editable(order)
    item = next((i for i in order.items if i.id == item_id), None)
    if item is None:
        raise OrderError(f"позиция {item_id} не найдена в заказе")
    if qty <= 0:
        await remove_order_item(session, order, item_id)
        return
    if qty > 999:
        raise OrderError("слишком много: максимум 999")
    item.qty = int(qty)
    await _recalc_total(session, order)
    await _note_change(session, order, f"{_line_title(item)} — теперь {qty} шт")
    await session.flush()


async def remove_order_item(session: AsyncSession, order: Order, item_id: int) -> None:
    """Убрать строку из заказа (например, товара не оказалось на складе)."""
    _ensure_editable(order)
    item = next((i for i in order.items if i.id == item_id), None)
    if item is None:
        raise OrderError(f"позиция {item_id} не найдена в заказе")
    title = _line_title(item)
    for entry in list(item.checklist):
        await session.delete(entry)
    await session.delete(item)
    await session.flush()
    await _recalc_total(session, order)
    await _note_change(session, order, f"убрано: {title}")
    await session.flush()


async def _note_change(session: AsyncSession, order: Order, what: str) -> None:
    """Системное сообщение в чат заказа: покупатель видит, что заказ изменился."""
    from shop.db import chat_repo

    text = (
        "Заказ изменён\n"
        f"• {what}\n"
        f"Итого: {_money_text(order.total)} ₽"
    )
    await chat_repo.add_message(
        session, order.id, author="owner", text=text, is_system=True,
    )


# Псевдо-тип для аргумента checkout (avoid importing model type cycle in signature).
from shop.db.models import PlatformAccount as PlatformAccountLike  # noqa: E402
