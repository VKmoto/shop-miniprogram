"""Репозиторий фасовок товара (product_variants).

Фасовка = «100 г», «1 кг», «250 мл»: своя цена и остаток. Покупатель может
набрать несколько фасовок одного товара, поэтому в корзине позиция — это пара
«товар + фасовка».

Товар без фасовок продолжает работать по-старому: цена и остаток берутся из
products, эти функции просто не вызываются.
"""
from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import ProductVariant


async def list_variants(
    session: AsyncSession, product_id: int, *, only_active: bool = False
) -> Sequence[ProductVariant]:
    stmt = (
        select(ProductVariant)
        .where(ProductVariant.product_id == product_id)
        .order_by(ProductVariant.position, ProductVariant.id)
    )
    if only_active:
        stmt = stmt.where(ProductVariant.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_variant(session: AsyncSession, variant_id: int) -> Optional[ProductVariant]:
    return await session.get(ProductVariant, variant_id)


async def next_position(session: AsyncSession, product_id: int) -> int:
    rows = await session.scalars(
        select(ProductVariant.position).where(ProductVariant.product_id == product_id)
    )
    positions = [int(p) for p in rows.all() if p is not None]
    return (max(positions) + 1) if positions else 0


async def add_variant(
    session: AsyncSession,
    product_id: int,
    *,
    label: str,
    price,
    stock: Optional[int] = None,
    position: Optional[int] = None,
) -> ProductVariant:
    if position is None:
        position = await next_position(session, product_id)
    variant = ProductVariant(
        product_id=product_id, label=label, price=price,
        stock=stock, position=position, is_active=True,
    )
    session.add(variant)
    await session.flush()
    return variant


async def update_variant(
    session: AsyncSession,
    variant_id: int,
    *,
    label: Optional[str] = None,
    price=None,
    stock: Optional[int] = None,
    stock_set: bool = False,
    position: Optional[int] = None,
    is_active: Optional[bool] = None,
) -> bool:
    """Обновить фасовку. stock меняем только при stock_set=True (можно обнулить)."""
    values: dict = {}
    if label is not None:
        values["label"] = label
    if price is not None:
        values["price"] = price
    if stock_set:
        values["stock"] = stock
    if position is not None:
        values["position"] = position
    if is_active is not None:
        values["is_active"] = is_active
    if not values:
        return False
    result = await session.execute(
        update(ProductVariant).where(ProductVariant.id == variant_id).values(**values)
    )
    return bool(result.rowcount)


async def delete_variant(session: AsyncSession, variant_id: int) -> bool:
    result = await session.execute(
        delete(ProductVariant).where(ProductVariant.id == variant_id)
    )
    return bool(result.rowcount)


async def delete_for_product(session: AsyncSession, product_id: int) -> None:
    await session.execute(
        delete(ProductVariant).where(ProductVariant.product_id == product_id)
    )


async def reorder(session: AsyncSession, product_id: int, ordered_ids: list[int]) -> None:
    for pos, variant_id in enumerate(ordered_ids):
        await session.execute(
            update(ProductVariant)
            .where(ProductVariant.id == variant_id,
                   ProductVariant.product_id == product_id)
            .values(position=pos)
        )
