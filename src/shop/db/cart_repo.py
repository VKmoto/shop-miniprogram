"""Репозиторий корзины: одна корзина на аккаунт, позиции product+qty.

Корзина — временное состояние, не деньги: цена берётся из товара при каждом
чтении/оформлении. Количество ограничено доменом (cart.MAX_QTY_PER_LINE).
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


async def add_item(session: AsyncSession, account_id: int, product_id: int, qty: int = 1) -> Cart:
    cart = await get_cart(session, account_id, create=True)
    existing = next((i for i in cart.items if i.product_id == product_id), None)
    if existing is None:
        session.add(CartItem(cart_id=cart.id, product_id=product_id, qty=max(1, qty)))
    else:
        existing.qty = existing.qty + max(1, qty)
    await session.flush()
    return await get_cart(session, account_id)


async def set_item(session: AsyncSession, account_id: int, product_id: int, qty: int) -> Cart:
    cart = await get_cart(session, account_id, create=True)
    existing = next((i for i in cart.items if i.product_id == product_id), None)
    if qty <= 0:
        if existing is not None:
            await session.delete(existing)
    elif existing is None:
        session.add(CartItem(cart_id=cart.id, product_id=product_id, qty=qty))
    else:
        existing.qty = qty
    await session.flush()
    return await get_cart(session, account_id)


async def remove_item(session: AsyncSession, account_id: int, product_id: int) -> Cart:
    cart = await get_cart(session, account_id)
    if cart is not None:
        existing = next((i for i in cart.items if i.product_id == product_id), None)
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
