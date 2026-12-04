"""Репозиторий аккаунтов и людей: узнавание покупателя по (platform, external_id).

Покупатель = PlatformAccount. Человек (Person) группирует аккаунты одного
человека; владелица — Person с is_owner. Внешний id мессенджера строкой (TG int,
MAX id), уникальность (platform, external_id) в схеме.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select

from shop.db.models import Person, PlatformAccount


async def get_account(
    session, platform: str, external_id: str
) -> Optional[PlatformAccount]:
    stmt = select(PlatformAccount).where(
        PlatformAccount.platform == platform,
        PlatformAccount.external_id == str(external_id),
    )
    return (await session.scalars(stmt)).first()


async def upsert_account(
    session,
    *,
    platform: str,
    external_id: str,
    display_name: Optional[str] = None,
    username: Optional[str] = None,
    photo_url: Optional[str] = None,
    person_id: Optional[int] = None,
) -> PlatformAccount:
    """Найти или создать аккаунт; обновить «видимые» поля, если пришли."""
    account = await get_account(session, platform, str(external_id))
    if account is None:
        account = PlatformAccount(
            platform=platform,
            external_id=str(external_id),
            display_name=display_name,
            username=username,
            photo_url=photo_url,
            person_id=person_id,
        )
        session.add(account)
        await session.flush()
        return account
    changed = False
    if display_name and account.display_name != display_name:
        account.display_name = display_name; changed = True
    if username and account.username != username:
        account.username = username; changed = True
    if photo_url and account.photo_url != photo_url:
        account.photo_url = photo_url; changed = True
    if person_id is not None and account.person_id is None:
        account.person_id = person_id; changed = True
    if changed:
        await session.flush()
    return account


async def set_owner(session, account: PlatformAccount) -> Person:
    """Пометить аккаунт как владелицу: создать/взять Person(is_owner=True)."""
    if account.person_id is not None:
        person = await session.get(Person, account.person_id)
        if person is not None:
            if not person.is_owner:
                person.is_owner = True
                await session.flush()
            return person
    person = Person(is_owner=True)
    session.add(person)
    await session.flush()
    account.person_id = person.id
    await session.flush()
    return person


async def is_owner_account(session, account: PlatformAccount) -> bool:
    if account.person_id is None:
        return False
    person = await session.get(Person, account.person_id)
    return bool(person and person.is_owner)
