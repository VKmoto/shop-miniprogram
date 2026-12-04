"""Репозиторий каталога: категории (дерево) и товары.

Читаем только активное для покупателя; владелец видит всё (методы *_admin).
Цена/название не «замораживаются» здесь — это делает orders при оформлении.
"""
from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import Category, Product, ProductMedia


async def list_categories(session: AsyncSession, *, only_active: bool = True) -> list[Category]:
    stmt = select(Category).order_by(Category.sort_order, Category.name)
    if only_active:
        stmt = stmt.where(Category.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_category(session: AsyncSession, category_id: int) -> Optional[Category]:
    return await session.get(Category, category_id)


async def list_products(
    session: AsyncSession,
    *,
    category_id: Optional[int] = None,
    only_active: bool = True,
) -> Sequence[Product]:
    stmt = select(Product).order_by(Product.position, Product.id)
    if only_active:
        stmt = stmt.where(Product.is_active.is_(True))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    return list((await session.scalars(stmt)).all())


async def get_product(
    session: AsyncSession, product_id: int, *, with_media: bool = True
) -> Optional[Product]:
    return await session.get(Product, product_id)


async def get_media(session: AsyncSession, media_id: int) -> Optional[ProductMedia]:
    return await session.get(ProductMedia, media_id)


async def count_products(session: AsyncSession) -> int:
    return int((await session.scalar(select(func.count(Product.id)))) or 0)
