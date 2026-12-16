"""Загрузка текущего single-tenant магазина в реестр (этап 1)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping, Optional
from urllib.parse import unquote, urlparse

from .registry import BotSpec, validate_slug


@dataclass
class DbCredentials:
    host: str
    port: int
    name: str
    user: str
    password: str


@dataclass
class CurrentShopSeed:
    slug: str
    name: str
    subdomain: str
    status: str
    bots: list[BotSpec]
    db: DbCredentials
    features: dict[str, Any]
    meta: dict[str, Any]


def parse_database_url(url: str) -> DbCredentials:
    """Разобрать postgresql:// DSN текущего магазина. Пароль остаётся в памяти."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in ("postgresql", "postgres"):
        raise ValueError("DATABASE_URL должен начинаться с postgresql:// или postgres://")
    host = parsed.hostname or ""
    name = (parsed.path or "").lstrip("/")
    user = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not host or not name or not user or not password:
        raise ValueError("DATABASE_URL должен содержать host, имя базы, пользователя и пароль")
    return DbCredentials(
        host=host,
        port=parsed.port or 5432,
        name=name,
        user=user,
        password=password,
    )


def _env_flag(env: Mapping[str, str], name: str) -> Optional[str]:
    value = (env.get(name) or "").strip()
    if value in ("", "0", "false", "no", "off"):
        return None
    return value


def current_shop_bots(env: Mapping[str, str]) -> list[BotSpec]:
    """Собрать ботов из переменных текущего приложения (без вывода секретов)."""
    webhook_secret = (env.get("WEBHOOK_SECRET") or "").strip() or None
    bots: list[BotSpec] = []
    tg_token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if tg_token:
        bots.append(
            BotSpec(
                platform="telegram",
                token=tg_token,
                owner_id=_env_flag(env, "TELEGRAM_OWNER_ID"),
                webhook_secret=webhook_secret,
            )
        )
    max_token = (env.get("MAX_BOT_TOKEN") or "").strip()
    if max_token:
        bots.append(
            BotSpec(
                platform="max",
                token=max_token,
                owner_id=_env_flag(env, "MAX_OWNER_ID"),
                webhook_secret=webhook_secret,
            )
        )
    if not bots:
        raise ValueError("в окружении нет ни одного токена бота")
    return bots


def current_shop_seed(env: Optional[Mapping[str, str]] = None) -> CurrentShopSeed:
    env = os.environ if env is None else env
    slug = validate_slug((env.get("SHOP_SLUG") or "shop").strip())
    subdomain = validate_slug((env.get("SHOP_SUBDOMAIN") or slug).strip())
    features: dict[str, Any] = {}
    raw_features = (env.get("SHOP_FEATURES") or "").strip()
    if raw_features:
        parsed_features = json.loads(raw_features)
        if not isinstance(parsed_features, dict):
            raise ValueError("SHOP_FEATURES должен быть JSON-объектом")
        features = parsed_features
    return CurrentShopSeed(
        slug=slug,
        name=(env.get("SHOP_NAME") or "Магазин").strip(),
        subdomain=subdomain,
        status=(env.get("SHOP_STATUS") or "active").strip(),
        bots=current_shop_bots(env),
        db=parse_database_url(env.get("DATABASE_URL") or ""),
        features=features,
        meta={
            "source": "current-single-tenant",
            "cutover": "pending",
            "imported_from_env": True,
        },
    )
