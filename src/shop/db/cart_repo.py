"""Репозиторий корзины: одна корзина на аккаунт, позиции «товар + фасовка».

Корзина — временное состояние, не деньги: цена берётся из товара/фасовки при
каждом чтении/оформлении. Количество ограничено доменом (cart.MAX_QTY_PER_LINE).

Позиция однозначна парой (product_id, variant_id): один товар в двух фасовках —
это две независимые строки. У товаров без фасовок variant_id = None.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from shop.db.models import Cart, CartItem


async def get_cart(session: AsyncSession, account_id: int, *, create: bool = False) -> Optional[Cart]:
    stmt = (
        select(Cart)
        .where(Cart.account_id == account_id)
        .options(selectinload(Cart.items))
    )
    cart = (await session.scalars(stmt)).first()
    if cart is None and create:
        cart = Cart(account_id=account_id)
        session.add(cart)
        await session.flush()
        # перезапросим с items, чтобы relationship был заполнен
        cart = (await session.scalars(stmt)).first()
    return cart


def _find(cart: Cart, product_id: int, variant_id: Optional[int]) -> Optional[CartItem]:
    """Строка корзины для пары «товар + фасовка» (None = без фасовки)."""
    for item in cart.items:
        if item.product_id == product_id and (item.variant_id or None) == (variant_id or None):
            return item
    return None


async def add_item(
    session: AsyncSession, account_id: int, product_id: int, qty: int = 1,
    *, variant_id: Optional[int] = None,
) -> Cart:
    """Добавить количество атомарно: без «прочитал → прибавил → записал».

    Раньше два одновременных нажатия «в корзину» могли потерять единицу или
    создать дубль строки. Теперь это один INSERT ... ON CONFLICT DO UPDATE:
    количество прибавляет сама база (qty = qty + N). Уникальность обеспечивают
    частичные индексы uq_cart_items_novariant / uq_cart_items_variant
    (миграция 0014): у товара без фасовки variant_id = NULL, а NULL-ы в Postgres
    не считаются равными, поэтому индексы раздельные.
    """
    from sqlalchemy import text

    cart = await get_cart(session, account_id, create=True)
    if cart is None:  # теоретически недостижимо: create=True
        raise RuntimeError("не удалось создать корзину")
    if variant_id is None:
        stmt = text(
            """
            INSERT INTO cart_items (cart_id, product_id, variant_id, qty, added_at)
            VALUES (:cart_id, :product_id, NULL, :qty, NOW())
            ON CONFLICT (cart_id, product_id, variant_id)
              WHERE variant_id IS NULL
            DO UPDATE SET qty = LEAST(cart_items.qty + EXCLUDED.qty, 999)
            """
        )
    else:
        stmt = text(
            """
            INSERT INTO cart_items (cart_id, product_id, variant_id, qty, added_at)
            VALUES (:cart_id, :product_id, :variant_id, :qty, NOW())
            ON CONFLICT (cart_id, product_id, variant_id)
              WHERE variant_id IS NOT NULL
            DO UPDATE SET qty = LEAST(cart_items.qty + EXCLUDED.qty, 999)
            """
        )
    await session.execute(
        stmt,
        {
            "cart_id": cart.id,
            "product_id": product_id,
            "variant_id": variant_id,
            "qty": max(1, qty),
        },
    )
    await session.flush()
    # перечитываем корзину, чтобы отдать актуальные позиции (и сбросить кэш ORM)
    session.expire_all()
    return await get_cart(session, account_id)


async def set_item(
    session: AsyncSession, account_id: int, product_id: int, qty: int,
    *, variant_id: Optional[int] = None,
) -> Cart:
    cart = await get_cart(session, account_id, create=True)
    existing = _find(cart, product_id, variant_id)
    if qty <= 0:
        if existing is not None:
            await session.delete(existing)
    elif existing is None:
        session.add(CartItem(
            cart_id=cart.id, product_id=product_id,
            variant_id=variant_id, qty=qty,
        ))
    else:
        existing.qty = qty
    await session.flush()
    return await get_cart(session, account_id)


async def remove_item(
    session: AsyncSession, account_id: int, product_id: int,
    *, variant_id: Optional[int] = None,
) -> Cart:
    cart = await get_cart(session, account_id)
    if cart is not None:
        existing = _find(cart, product_id, variant_id)
        if existing is not None:
            await session.delete(existing)
            await session.flush()
    return await get_cart(session, account_id)


async def clear(session: AsyncSession, account_id: int) -> None:
    cart = await get_cart(session, account_id)
    if cart is not None:
        for item in list(cart.items):
            await session.delete(item)
        await session.delete(cart)
        await session.flush()
