"""Подключение к управляющей базе."""
from __future__ import annotations

from typing import Optional

from shop.db.session import Database

from .settings import control_database_url


def control_database(url: Optional[str] = None) -> Database:
    """Database для control DB. DSN берётся из CONTROL_DATABASE_URL."""
    return Database(url or control_database_url())
