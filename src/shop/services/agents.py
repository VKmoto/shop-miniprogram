"""Агенты: настройки владельца, токены, проверка и лимиты.

Всё, что касается внешних агентов, живёт здесь, чтобы API-слой оставался
тонким. Настройки читаются из таблицы `settings` под ключом `agents`.

Зачем так:
- владелец решает, разрешены ли ассистенты покупателей и его собственный;
- по умолчанию всё ВЫКЛЮЧЕНО: публичный API не должен включаться сам;
- подтверждение заказа по умолчанию ВКЛючено (безопасный режим);
- токен хранится только как SHA-256: утечка дампа БД не даёт доступа.
"""
from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shop.db.models import ApiAgent, Setting

SETTINGS_KEY = "agents"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "buyer_enabled": False,
    "owner_enabled": False,
    "require_confirmation": True,
    "max_orders_per_hour": 20,
    "max_messages_per_minute": 30,
    "sandbox": False,
}


@dataclass(frozen=True)
class AgentSettings:
    enabled: bool
    buyer_enabled: bool
    owner_enabled: bool
    require_confirmation: bool
    max_orders_per_hour: int
    max_messages_per_minute: int
    sandbox: bool

    def allows(self, kind: str) -> bool:
        if not self.enabled:
            return False
        if kind == "owner":
            return self.owner_enabled
        return self.buyer_enabled

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "buyer_enabled": self.buyer_enabled,
            "owner_enabled": self.owner_enabled,
            "require_confirmation": self.require_confirmation,
            "max_orders_per_hour": self.max_orders_per_hour,
            "max_messages_per_minute": self.max_messages_per_minute,
            "sandbox": self.sandbox,
        }


def _to_settings(raw: dict[str, Any] | None) -> AgentSettings:
    merged = {**DEFAULTS, **(raw or {})}
    return AgentSettings(
        enabled=bool(merged["enabled"]),
        buyer_enabled=bool(merged["buyer_enabled"]),
        owner_enabled=bool(merged["owner_enabled"]),
        require_confirmation=bool(merged["require_confirmation"]),
        max_orders_per_hour=int(merged["max_orders_per_hour"]),
        max_messages_per_minute=int(merged["max_messages_per_minute"]),
        sandbox=bool(merged["sandbox"]),
    )


async def get_settings(session: AsyncSession) -> AgentSettings:
    row = await session.get(Setting, SETTINGS_KEY)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    return _to_settings(value)


async def update_settings(session: AsyncSession, patch: dict[str, Any]) -> AgentSettings:
    """Частичное обновление: приходят только те ключи, что меняет админка."""
    row = await session.get(Setting, SETTINGS_KEY)
    current = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    for key, value in patch.items():
        if key in DEFAULTS:
            current[key] = value
    if row is None:
        session.add(Setting(key=SETTINGS_KEY, value=current))
    else:
        row.value = current
    await session.flush()
    return _to_settings(current)


# ------------------------------------------------------------------ токены
def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    """Токен показывается владельцу один раз; в БД — только хеш."""
    return "agt_" + secrets.token_urlsafe(32)


def token_hint(token: str) -> str:
    return token[:8] + "…" + token[-4:]


def _scopes(kind: str) -> list[str]:
    if kind == "owner":
        return [
            "catalog:read", "orders:read", "orders:write", "orders:status",
            "chat:read", "chat:write", "stats:read",
        ]
    return ["catalog:read", "orders:write", "orders:read", "chat:read", "chat:write"]


def scopes_for(kind: str) -> list[str]:
    return _scopes(kind)


@dataclass(frozen=True)
class AgentAuth:
    agent: ApiAgent
    settings: AgentSettings

    @property
    def kind(self) -> str:
        return self.agent.kind

    @property
    def scopes(self) -> list[str]:
        return _scopes(self.agent.kind)

    def can(self, scope: str) -> bool:
        return scope in self.scopes


async def authenticate(session: AsyncSession, token: str) -> tuple[Optional[AgentAuth], str]:
    """Проверить токен и политику магазина.

    Возвращает (auth, код_ошибки). Код пустой — всё хорошо; иначе:
    unauthorized | agent_disabled | kind_disabled.
    """
    if not token:
        return None, "unauthorized"
    row = (await session.scalars(
        select(ApiAgent).where(ApiAgent.token_hash == hash_token(token))
    )).first()
    if row is None or not row.is_active:
        return None, "unauthorized"
    settings = await get_settings(session)
    if not settings.enabled:
        return None, "agent_disabled"
    if not settings.allows(row.kind):
        return None, "kind_disabled"
    row.last_used_at = row_utcnow()
    return AgentAuth(agent=row, settings=settings), ""


def row_utcnow():
    from shop.db.models import utcnow

    return utcnow()


# ------------------------------------------------------------------ лимиты
_rate: dict[int, list[float]] = {}


def check_rate(agent_id: int, per_minute: int) -> bool:
    """Простой лимит запросов в скользящем окне минуты (на процесс)."""
    now = time.monotonic()
    hits = [t for t in _rate.get(agent_id, []) if now - t < 60.0]
    if len(hits) >= max(1, per_minute):
        _rate[agent_id] = hits
        return False
    hits.append(now)
    _rate[agent_id] = hits
    return True


def reset_rate_limits() -> None:
    _rate.clear()
