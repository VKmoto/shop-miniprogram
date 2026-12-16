"""Реестр магазинов: валидация, создание и поиск tenant-записей.

Здесь только управляющие данные. Реальные tenant DB создаются провижинингом
(этап 4 плана); реестр хранит их параметры и зашифрованные секреты.
"""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .crypto import SecretBox
from .models import Plan, Tenant, TenantBot, TenantDomain


PLATFORMS = ("telegram", "max")
TENANT_STATUSES = ("provisioning", "active", "suspended", "deleting")
RESERVED_SLUGS = {
    "admin", "hooks", "www", "api", "app", "mail", "static", "assets",
    "media", "cdn", "support", "root", "platform",
}
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,253}[a-z0-9])?$")


@dataclass
class BotSpec:
    """Данные бота для регистрации магазина. Токен здесь ещё в открытом виде."""

    platform: str
    token: str
    owner_id: Optional[str] = None
    bot_username: Optional[str] = None
    bot_id: Optional[str] = None
    webhook_secret: Optional[str] = None
    enabled: bool = True


def validate_slug(value: str) -> str:
    """Проверить slug и вернуть канонический lowercase-вариант."""
    slug = (value or "").strip().lower()
    if not slug:
        raise ValueError("slug магазина не может быть пустым")
    if slug in RESERVED_SLUGS:
        raise ValueError(f"slug «{slug}» зарезервирован для служебного поддомена")
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError(
            "slug должен состоять из строчных латинских букв, цифр и дефиса; "
            "начинаться и заканчиваться буквой/цифрой; без точек и пробелов"
        )
    return slug


def validate_platform(platform: str) -> str:
    value = (platform or "").strip().lower()
    if value not in PLATFORMS:
        raise ValueError(f"неизвестная платформа: {platform!r}; допустимо: {', '.join(PLATFORMS)}")
    return value


def generate_webhook_secret() -> str:
    """Случайный секрет вебхука: только [0-9a-f], 48 символов."""
    return secrets.token_hex(24)


def platform_domain() -> str:
    return (os.getenv("PLATFORM_DOMAIN") or "aikeybot.ru").strip().strip(".")


def tenant_host(slug: str, domain: Optional[str] = None) -> str:
    """Построить основной hostname магазина: <slug>.<домен платформы>."""
    normalized = validate_slug(slug)
    base = (domain or platform_domain()).strip().lower().strip(".")
    if not _DOMAIN_RE.fullmatch(base):
        raise ValueError(f"некорректный домен платформы: {base!r}")
    return f"{normalized}.{base}"


def _secret_box(master_key: Optional[str | SecretBox] = None) -> SecretBox:
    if isinstance(master_key, SecretBox):
        return master_key
    if master_key is not None:
        return SecretBox(master_key)
    return SecretBox.from_env()


async def create_plan(
    session: AsyncSession,
    *,
    code: str,
    name: str,
    price_month: Decimal | str | int | float = Decimal("0"),
    currency: str = "RUB",
    features: Optional[Mapping[str, Any]] = None,
    limits: Optional[Mapping[str, Any]] = None,
    is_active: bool = True,
) -> Plan:
    plan = Plan(
        code=(code or "").strip(),
        name=(name or "").strip(),
        price_month=Decimal(str(price_month)),
        currency=(currency or "RUB").strip().upper(),
        features=dict(features or {}),
        limits=dict(limits or {}),
        is_active=is_active,
    )
    if not plan.code or not plan.name:
        raise ValueError("у тарифа должны быть code и name")
    session.add(plan)
    await session.flush()
    return plan


async def create_tenant(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
    bots: list[BotSpec],
    subdomain: Optional[str] = None,
    domain: Optional[str] = None,
    plan_id: Optional[int] = None,
    features: Optional[Mapping[str, Any]] = None,
    meta: Optional[Mapping[str, Any]] = None,
    status: str = "provisioning",
    db_host: Optional[str] = None,
    db_port: Optional[int] = None,
    db_name: Optional[str] = None,
    db_user: Optional[str] = None,
    db_password: Optional[str] = None,
    master_key: Optional[str | SecretBox] = None,
) -> Tenant:
    """Создать магазин, его ботов и основной домен в одной транзакции сессии."""
    slug = validate_slug(slug)
    subdomain = validate_slug(subdomain or slug)
    if status not in TENANT_STATUSES:
        raise ValueError(f"неизвестный статус магазина: {status!r}")
    if not (name or "").strip():
        raise ValueError("название магазина не может быть пустым")
    if not bots:
        raise ValueError("у магазина должен быть хотя бы один бот")
    if domain is not None:
        host = f"{validate_slug(subdomain)}.{domain.strip().lower().strip('.')}"
    else:
        host = tenant_host(subdomain)

    box = _secret_box(master_key)
    seen_platforms: set[str] = set()
    prepared: list[dict[str, Any]] = []
    for spec in bots:
        platform = validate_platform(spec.platform)
        if platform in seen_platforms:
            raise ValueError(f"платформа {platform} указана дважды")
        seen_platforms.add(platform)
        if not (spec.token or "").strip():
            raise ValueError(f"пустой токен для платформы {platform}")
        prepared.append(
            {
                "platform": platform,
                "token_enc": box.encrypt(spec.token.strip()),
                "webhook_secret_enc": box.encrypt(spec.webhook_secret or generate_webhook_secret()),
                "owner_id": str(spec.owner_id) if spec.owner_id is not None else None,
                "bot_username": (spec.bot_username or "").strip() or None,
                "bot_id": str(spec.bot_id) if spec.bot_id is not None else None,
                "enabled": bool(spec.enabled),
            }
        )

    db_password_enc = None
    if db_password:
        db_password_enc = box.encrypt(db_password)

    tenant = Tenant(
        slug=slug,
        name=name.strip(),
        status=status,
        plan_id=plan_id,
        subdomain=subdomain,
        features=dict(features or {}),
        meta=dict(meta or {}),
        db_host=db_host,
        db_port=db_port,
        db_name=db_name,
        db_user=db_user,
        db_password_enc=db_password_enc,
    )
    session.add(tenant)
    await session.flush()

    for data in prepared:
        session.add(TenantBot(tenant_id=tenant.id, **data))
    session.add(
        TenantDomain(
            tenant_id=tenant.id,
            hostname=host,
            is_primary=True,
            kind="subdomain",
            cert_status="unknown" if status == "active" else "pending",
        )
    )
    await session.flush()
    return tenant


async def get_tenant_by_slug(session: AsyncSession, slug: str) -> Optional[Tenant]:
    return await session.scalar(select(Tenant).where(Tenant.slug == validate_slug(slug)))


async def get_tenant_by_host(session: AsyncSession, hostname: str) -> Optional[Tenant]:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return None
    return await session.scalar(
        select(Tenant).join(TenantDomain).where(TenantDomain.hostname == host)
    )


async def list_tenants(session: AsyncSession) -> list[Tenant]:
    result = await session.scalars(select(Tenant).order_by(Tenant.created_at, Tenant.slug))
    return list(result)


async def get_tenant_bots(session: AsyncSession, tenant_id) -> list[TenantBot]:
    result = await session.scalars(
        select(TenantBot).where(TenantBot.tenant_id == tenant_id).order_by(TenantBot.platform)
    )
    return list(result)


async def get_tenant_primary_host(session: AsyncSession, tenant_id) -> Optional[str]:
    domain = await session.scalar(
        select(TenantDomain).where(
            TenantDomain.tenant_id == tenant_id,
            TenantDomain.is_primary.is_(True),
        )
    )
    return domain.hostname if domain is not None else None
