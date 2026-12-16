"""Настройки управляющего контура (читаются из окружения)."""
from __future__ import annotations

import os


class ControlSettingsError(RuntimeError):
    pass


def control_database_url() -> str:
    url = (os.getenv("CONTROL_DATABASE_URL") or "").strip()
    if not url:
        raise ControlSettingsError(
            "CONTROL_DATABASE_URL не задан: управляющей базе нужен отдельный DSN"
        )
    return url


def platform_master_key() -> str:
    key = (os.getenv("PLATFORM_MASTER_KEY") or "").strip()
    if not key:
        raise ControlSettingsError(
            "PLATFORM_MASTER_KEY не задан: без него нельзя шифровать секреты реестра"
        )
    return key


def platform_domain() -> str:
    """Базовый домен платформы для поддоменов магазинов."""
    return (os.getenv("PLATFORM_DOMAIN") or "aikeybot.ru").strip().strip(".")


def admin_host() -> str:
    """Домен браузерной панели хостера."""
    return (os.getenv("PLATFORM_ADMIN_HOST") or "admin.aikeybot.ru").strip().lower()


def hooks_host() -> str:
    """Домен централизованного приёма вебхуков ботов."""
    return (os.getenv("PLATFORM_HOOKS_HOST") or "hooks.aikeybot.ru").strip().lower()
