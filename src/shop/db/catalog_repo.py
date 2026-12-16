"""Репозиторий каталога: категории (дерево) и товары.

Читаем только активное для покупателя; владелец видит всё (методы *_admin).
Цена/название не «замораживаются» здесь — это делает orders при оформлении.
"""
from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import delete as sa_delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from shop.db.models import (
    CartItem,
    Category,
    Product,
    ProductMedia,
    ProductVariant,
    PromoMessage,
)


async def list_categories(session: AsyncSession, *, only_active: bool = True) -> list[Category]:
    stmt = select(Category).order_by(Category.sort_order, Category.name)
    if only_active:
        stmt = stmt.where(Category.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_category(session: AsyncSession, category_id: int) -> Optional[Category]:
    return await session.get(Category, category_id)


async def list_products_page(
    session: AsyncSession,
    *,
    limit: int = 24,
    offset: int = 0,
    query: Optional[str] = None,
    category_id: Optional[int] = None,
    only_active: bool = True,
) -> tuple[list[Product], int]:
    """Одна страница каталога + общее количество (для «есть ли ещё»).

    Каталог грузим порциями: первый экран приходит быстро, остальное — по мере
    прокрутки. Поиск и фильтр по разделу считаются на сервере, иначе поиск
    работал бы только по уже загруженным карточкам.
    """
    conditions = []
    if only_active:
        conditions.append(Product.is_active.is_(True))
    if category_id is not None:
        conditions.append(Product.category_id == category_id)
    if query:
        conditions.append(Product.title.ilike(f"%{query.strip()}%"))

    count_stmt = select(func.count(Product.id))
    page_stmt = (
        select(Product)
        .options(
            selectinload(Product.media),
            selectinload(Product.variants).selectinload(ProductVariant.media),
        )
        .order_by(Product.position, Product.id)
    )
    for cond in conditions:
        count_stmt = count_stmt.where(cond)
        page_stmt = page_stmt.where(cond)

    total = int((await session.scalar(count_stmt)) or 0)
    rows = (await session.scalars(page_stmt.limit(limit).offset(offset))).all()
    return list(rows), total


async def list_products(
    session: AsyncSession,
    *,
    category_id: Optional[int] = None,
    only_active: bool = True,
    with_relations: bool = False,
) -> Sequence[Product]:
    """Список товаров.

    with_relations=True — сразу подтягивает медиа и фасовки с их медиа тремя
    запросами (selectinload). Без этого витрина делала по 2 запроса на товар
    (N+1) и «Заказы/Товары» открывались заметно дольше.
    """
    stmt = select(Product).order_by(Product.position, Product.id)
    if only_active:
        stmt = stmt.where(Product.is_active.is_(True))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if with_relations:
        stmt = stmt.options(
            selectinload(Product.media),
            selectinload(Product.variants).selectinload(ProductVariant.media),
        )
    return list((await session.scalars(stmt)).all())


async def get_product(
    session: AsyncSession, product_id: int, *, with_media: bool = True
) -> Optional[Product]:
    return await session.get(Product, product_id)


async def get_media(session: AsyncSession, media_id: int) -> Optional[ProductMedia]:
    return await session.get(ProductMedia, media_id)


async def count_products(session: AsyncSession) -> int:
    return int((await session.scalar(select(func.count(Product.id)))) or 0)


async def product_counts_by_category(session: AsyncSession) -> dict[int, int]:
    """Сколько товаров висит НЕПОСРЕДСТВЕННО на каждом разделе (для админки).

    Товар лежит в одном разделе-листе, поэтому «товаров в разделе» = товары с
    category_id = id раздела. Сумму по поддереву фронт считает сам при нужде.
    """
    rows = await session.execute(
        select(Product.category_id, func.count(Product.id))
        .where(Product.category_id.is_not(None))
        .group_by(Product.category_id)
    )
    return {cid: int(n) for cid, n in rows.all() if cid is not None}


async def collect_subtree_ids(session: AsyncSession, root_id: int) -> list[int]:
    """id всех разделов под root_id включительно (итеративно, без рекурсии в БД).

    Обходим детей пачками: на каталоге магазина десятки разделов, один запрос
    на уровень дешевле рекурсивного CTE и не упирается в диалект.
    """
    seen = [root_id]
    frontier = [root_id]
    while frontier:
        rows = (await session.scalars(
            select(Category.id).where(Category.parent_id.in_(frontier))
        )).all()
        frontier = [int(r) for r in rows if int(r) not in seen]
        seen.extend(frontier)
    return seen


async def delete_products(session: AsyncSession, product_ids: list[int]) -> int:
    """Удалить товары, расчистив ссылки, что иначе упёрлись бы в FK. Вернёт число.

    Порядок важен:
    1. позиции корзин (cart_items.product_id — FK без ondelete: удаление товара,
       который лежит у кого-то в корзине, без этой чистки упало бы ошибкой БД);
    2. обложки промо (promo_messages.cover_media_id → product_media; у медиа при
       удалении товара сработал бы CASCADE, и промо осталось бы с висячей ссылкой);
    3. сами товары (их медиа уходят каскадом product_media.product_id CASCADE).
    order_items.product_id при этом SET NULL — история заказов не страдает:
    название/цена позиции сохранены снапшотами (SPEC §2.7).
    """
    if not product_ids:
        return 0
    await session.execute(
        CartItem.__table__.delete().where(CartItem.product_id.in_(product_ids))
    )
    await session.execute(
        PromoMessage.__table__.update()
        .where(PromoMessage.cover_media_id.in_(
            select(ProductMedia.id).where(ProductMedia.product_id.in_(product_ids))
        ))
        .values(cover_media_id=None)
    )
    await session.execute(
        sa_delete(Product).where(Product.id.in_(product_ids))
    )
    return len(product_ids)


async def delete_category_subtree(session: AsyncSession, subtree_ids: list[int]) -> int:
    """Удалить разделы (поддерево) со всеми их товарами; вернуть число товаров.

    Товары раздела снимаем тем же путём, что и удаление товара из карточки
    (delete_products — корзины/промо/медиа). Разделы удаляем разом ВСЁ поддерево
    по id: bulk-delete обходит ORM-cascade, поэтому родители и дети идут одним
    запросом — иначе родитель не переживёт детей на висячем FK.
    """
    if not subtree_ids:
        return 0
    product_ids = list((await session.scalars(
        select(Product.id).where(Product.category_id.in_(subtree_ids))
    )).all())
    removed = await delete_products(session, product_ids)
    await session.execute(Category.__table__.delete().where(Category.id.in_(subtree_ids)))
    return removed

async def reorder_products(session: AsyncSession, ordered_ids: list[int]) -> None:
    """Задать порядок товаров: position = индекс в списке.

    Каталог и админка сортируются по (position, id), поэтому один и тот же
    порядок виден и владелице, и покупателю. Товары, которых нет в списке
    (например, созданные параллельно), уходят в конец, чтобы не потеряться.
    """
    seen: set[int] = set()
    pos = 0
    for pid in ordered_ids:
        product = await session.get(Product, int(pid))
        if product is None or int(pid) in seen:
            continue
        product.position = pos
        seen.add(int(pid))
        pos += 1
    rest = (await session.scalars(
        select(Product).where(~Product.id.in_(seen)).order_by(Product.position, Product.id)
    )).all()
    for product in rest:
        product.position = pos
        pos += 1
    await session.flush()


async def assign_missing_product_categories(session: AsyncSession) -> int:
    """Присвоить товарам без раздела первый попавшийся (минимальный id).

    Нужно для старых товаров, созданных до того, как раздел стал обязательным.
    Идемпотентно; если разделов ещё нет — ничего не делает и возвращает 0.
    """
    first_id = await session.scalar(select(Category.id).order_by(Category.id).limit(1))
    if first_id is None:
        return 0
    products = list((await session.scalars(
        select(Product).where(Product.category_id.is_(None))
    )).all())
    for product in products:
        product.category_id = int(first_id)
    await session.flush()
    return len(products)
