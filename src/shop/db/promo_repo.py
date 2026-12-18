"""Репозиторий промо-сообщений (SPEC §6.6).

Промо-сообщение — это «витрина-вход»: текст + опциональная обложка (cover_media_id
на product_media) + одна крупная кнопка «Открыть магазин» + список MAX-чатов, куда
бот сам постит и крепит. Массовых очередей НЕТ — владелец ведёт всё вручную.

Паттерн репозиториев тот же, что в catalog_repo / account_repo / media_repo:
все функции принимают АКТИВНУЮ AsyncSession; коммитит вызывающий — контекст
`database.session()` из db/session.py делает commit на выходе.

Код атрибуции (`code`) — короткий, уникальный (уникальность держит колонка
PromoMessage.code unique=True). Он же уходит в deep-link как `startapp=<код>`
и возвращается в initDataUnsafe.start_param, откуда пишется в Order.source.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional, Sequence

# ВАЖНО: sqlalchemy-конструкторы update/delete импортируем с префиксом sql_, иначе
# они затираются одноимёнными async-функциями репозитория ниже (модульные имена), и
# `update(PromoMessage)` внутри них вызывал бы саму себя → TypeError (поймано CI).
from sqlalchemy import delete as sql_delete, select, update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import PromoMessage

# Поля, которые разрешено менять через update — защита от случайного SET мусора.
_UPDATABLE = {
    "code", "text", "cover_media_id", "targets", "is_active",
    # товарное промо (миграция 0020_promo_product)
    "product_id", "sections", "excluded_media_ids", "description_override",
}


def generate_code() -> str:
    """Сгенерировать короткий уникальный код атрибуции: `promo_<uuid8>`.

    Префикс `promo_` сразу видно в Order.source (статистика «откуда пришёл
    заказ»); uuid4().hex[:8] даёт ~4 млрд вариантов — для ручного магазина
    столкновение практически невозможно, а уникальность на всякий случай
    добирает колонка unique=True (повтор → IntegrityError, обрабатывает API).
    """
    return f"promo_{uuid.uuid4().hex[:8]}"


async def list_all(
    session: AsyncSession, *, only_active: bool = False
) -> Sequence[PromoMessage]:
    """Список промо-сообщений для админки. Сверху — свежие (created_at DESC)."""
    stmt = select(PromoMessage).order_by(PromoMessage.created_at.desc(), PromoMessage.id.desc())
    if only_active:
        stmt = stmt.where(PromoMessage.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get(session: AsyncSession, promo_id: int) -> Optional[PromoMessage]:
    """Промо по id (или None)."""
    return await session.get(PromoMessage, promo_id)


async def get_by_code(session: AsyncSession, code: str) -> Optional[PromoMessage]:
    """Промо по коду атрибуции — используется при разрешении start_param."""
    if not code:
        return None
    stmt = select(PromoMessage).where(PromoMessage.code == code)
    return (await session.scalars(stmt)).first()


async def create(
    session: AsyncSession,
    *,
    code: str,
    text: str,
    cover_media_id: Optional[int] = None,
    targets: Optional[list[dict[str, Any]]] = None,
    is_active: bool = True,
    product_id: Optional[int] = None,
    sections: Optional[list[str]] = None,
    excluded_media_ids: Optional[list[int]] = None,
    description_override: str = "",
) -> PromoMessage:
    """Создать промо-сообщение.

    `targets` — список MAX-чатов вида
        [{"platform":"max","chat_id":"...","message_id":None,"pinned":False}, ...]
    (для TG-чатов здесь быть не должно — TG владелец пересылает сам).
    Товарное промо дополнительно задаёт product_id (+ блоки/исключения/правка
    описания); у классического промо эти поля остаются пустыми.
    Flush — чтобы id был доступен сразу (как в media_repo.add_media).
    """
    promo = PromoMessage(
        code=code,
        text=text,
        cover_media_id=cover_media_id,
        targets=list(targets or []),
        is_active=is_active,
        product_id=product_id,
        sections=list(sections or []),
        excluded_media_ids=[int(i) for i in (excluded_media_ids or [])],
        description_override=description_override or "",
    )
    session.add(promo)
    await session.flush()
    return promo


async def update(session: AsyncSession, promo_id: int, **fields: Any) -> bool:
    """Обновить разрешённые поля промо. False — если строки нет.

    Разрешены только поля из _UPDATABLE (code/text/cover_media_id/targets/is_active);
    неизвестное поле — ValueError (русское сообщение), чтобы ошибка всплыла на этапе
    сборки, а не тихо игнорировалась.
    """
    unknown = set(fields) - _UPDATABLE
    if unknown:
        raise ValueError(f"неизвестные поля промо для обновления: {', '.join(sorted(unknown))}")
    if not fields:
        return False
    result = await session.execute(
        sql_update(PromoMessage).where(PromoMessage.id == promo_id).values(**fields)
    )
    return bool(result.rowcount)


async def set_targets(
    session: AsyncSession, promo_id: int, targets: list[dict[str, Any]]
) -> bool:
    """Заменить список MAX-чатов целиком (владелец ведёт его вручную, SPEC §6.6).

    JSONB перезаписываем ЦЕЛИКОМ присваиванием нового списка — так SQLAlchemy
    детектит изменение (мутация in-place внутри JSONB не трекается).
    """
    result = await session.execute(
        sql_update(PromoMessage)
        .where(PromoMessage.id == promo_id)
        .values(targets=list(targets or []))
    )
    return bool(result.rowcount)


async def update_target(
    session: AsyncSession,
    promo_id: int,
    *,
    chat_id: str,
    message_id: Optional[str] = None,
    pinned: Optional[bool] = None,
) -> bool:
    """Точечно дописать message_id/pinned одному MAX-чату из targets.

    Нужен после успешной публикации/закрепления в воркере MAX: там мы получаем
    mid отправленного сообщения и факт пина — их удобно сохранить обратно.
    Читаем строку, меняем JSONB присваиванием нового списка (см. set_targets).
    """
    promo = await session.get(PromoMessage, promo_id)
    if promo is None:
        return False
    targets = [dict(t) for t in (promo.targets or []) if isinstance(t, dict)]
    changed = False
    for t in targets:
        if str(t.get("chat_id")) == str(chat_id) and t.get("platform") == "max":
            if message_id is not None:
                t["message_id"] = message_id
            if pinned is not None:
                t["pinned"] = pinned
            changed = True
    if not changed:
        return False
    promo.targets = targets
    await session.flush()
    return True


async def delete(session: AsyncSession, promo_id: int) -> bool:
    """Удалить промо-сообщение. False — если строки нет."""
    result = await session.execute(
        sql_delete(PromoMessage).where(PromoMessage.id == promo_id)
    )
    return bool(result.rowcount)


async def cover_used_by_other(
    session: AsyncSession, cover_media_id: int, *, exclude_id: Optional[int] = None
) -> bool:
    """Ссылается ли какое-нибудь промо на эту обложку (кроме exclude_id).

    Нужна очистке осиротевших обложек: перед удалением строки ProductMedia
    проверяем, что на неё не опирается другое промо-сообщение.
    """
    stmt = select(PromoMessage.id).where(PromoMessage.cover_media_id == cover_media_id)
    if exclude_id is not None:
        stmt = stmt.where(PromoMessage.id != exclude_id)
    return (await session.scalars(stmt)).first() is not None
