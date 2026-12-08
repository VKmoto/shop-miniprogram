"""Репозиторий ProductMedia — только то, чего НЕ хватает в catalog_repo.

catalog_repo уже покрывает чтение (get_media по id, get_product с media) —
переиспользуем его, не плодим дублей. Здесь — запись: добавление строк медиа,
пометка is_broken (self-heal), удаление и переупорядочивание.

Все функции принимают активную AsyncSession (коммитит вызывающий — контекст
`database.session()` из db/session.py делает commit на выходе).
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import ProductMedia


async def add_media(
    session: AsyncSession,
    product_id: Optional[int],
    kind: str,
    *,
    tg_file_id: Optional[str] = None,
    max_token: Optional[str] = None,
    messenger_mid: Optional[str] = None,
    variant_id: Optional[int] = None,
    sort_order: int = 0,
    width: Optional[int] = None,
    height: Optional[int] = None,
    duration: Optional[int] = None,
) -> ProductMedia:
    """Создать строку ProductMedia (flush — чтобы id был доступен сразу).

    product_id=None — это обложка промо-сообщения, не привязанная к товару (SPEC §6.6).
    variant_id — фото конкретной фасовки (иначе фото самого товара).
    """
    media = ProductMedia(
        product_id=product_id,
        kind=kind,
        tg_file_id=tg_file_id,
        max_token=max_token,
        messenger_mid=messenger_mid,
        variant_id=variant_id,
        sort_order=sort_order,
        width=width,
        height=height,
        duration=duration,
        is_broken=False,
    )
    session.add(media)
    await session.flush()
    return media


async def set_broken(
    session: AsyncSession, media_id: int, broken: bool = True
) -> bool:
    """Пометить медиа битым/исправным. False — если строки нет."""
    result = await session.execute(
        update(ProductMedia).where(ProductMedia.id == media_id).values(is_broken=broken)
    )
    return bool(result.rowcount)


async def delete_media(session: AsyncSession, media_id: int) -> bool:
    """Удалить строку медиа (файл в мессенджере остаётся — он нам больше не нужен,
    но и не мешает; TG-файлы чистятся сами со временем)."""
    result = await session.execute(
        delete(ProductMedia).where(ProductMedia.id == media_id)
    )
    return bool(result.rowcount)


async def set_ids_for(
    session: AsyncSession,
    media_id: int,
    *,
    tg_file_id: Optional[str] = None,
    max_token: Optional[str] = None,
    messenger_mid: Optional[str] = None,
    is_broken: Optional[bool] = None,
) -> bool:
    """Обновить идентификаторы существующей строки (для replace_media).

    None-поля не трогаем: можно подменить только tg_file_id или только max_token.
    """
    values: dict = {}
    if tg_file_id is not None:
        values["tg_file_id"] = tg_file_id
    if max_token is not None:
        values["max_token"] = max_token
    if messenger_mid is not None:
        values["messenger_mid"] = messenger_mid
    if is_broken is not None:
        values["is_broken"] = is_broken
    if not values:
        return False
    result = await session.execute(
        update(ProductMedia).where(ProductMedia.id == media_id).values(**values)
    )
    return bool(result.rowcount)


async def reorder(session: AsyncSession, product_id: int, ordered_ids: list[int]) -> None:
    """Выставить sort_order по порядку id (картотека фото в карточке товара)."""
    for pos, mid in enumerate(ordered_ids):
        await session.execute(
            update(ProductMedia)
            .where(ProductMedia.id == mid, ProductMedia.product_id == product_id)
            .values(sort_order=pos)
        )


async def next_sort_order(session: AsyncSession, product_id: int) -> int:
    """Следующий sort_order для нового медиа товара (макс+1, 0 если пусто)."""
    from sqlalchemy import func

    current = await session.scalar(
        select(func.max(ProductMedia.sort_order)).where(
            ProductMedia.product_id == product_id
        )
    )
    return 0 if current is None else int(current) + 1
