"""Шифрование секретов управляющего контура (токены ботов, пароли tenant DB).

Мастер-ключ платформы НЕ хранится в control DB и не попадает в её бэкапы.
Источник — переменная окружения PLATFORM_MASTER_KEY (Fernet-ключ, 32 байта в
base64url). Генерация: `python -m shop.control.cli master-key` или
`SecretBox.generate_master_key()`.

Формат значения — обычный Fernet-токен; он включает версию и срок жизни не
требует. Позже можно добавить ротацию ключей, не меняя колонки БД.
"""
from __future__ import annotations

import os
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken


class SecretBoxError(RuntimeError):
    """Не удалось расшифровать/зашифровать секрет."""


def generate_master_key() -> str:
    """Сгенерировать новый Fernet-ключ для PLATFORM_MASTER_KEY."""
    return Fernet.generate_key().decode("ascii")


class SecretBox:
    """Симметричное шифрование секретов платформы."""

    ENV_VAR = "PLATFORM_MASTER_KEY"

    def __init__(self, key: str | bytes) -> None:
        if isinstance(key, bytes):
            key = key.decode("ascii")
        key = (key or "").strip()
        if not key:
            raise SecretBoxError(
                "PLATFORM_MASTER_KEY пуст: без него нельзя шифровать секреты реестра"
            )
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise SecretBoxError(
                "PLATFORM_MASTER_KEY должен быть Fernet-ключом (base64url, 32 байта)"
            ) from exc

    @classmethod
    def from_env(cls, env_var: Optional[str] = None) -> "SecretBox":
        name = env_var or cls.ENV_VAR
        value = (os.getenv(name) or "").strip()
        if not value:
            raise SecretBoxError(
                f"{name} не задан: без него нельзя шифровать секреты реестра"
            )
        return cls(value)

    def encrypt(self, plaintext: str) -> str:
        if plaintext is None:
            raise SecretBoxError("нельзя зашифровать пустое значение")
        try:
            return self._fernet.encrypt(str(plaintext).encode("utf-8")).decode("ascii")
        except Exception as exc:  # noqa: BLE001 — не раскрываем секрет в тексте
            raise SecretBoxError("не удалось зашифровать секрет") from exc

    def decrypt(self, token: str) -> str:
        if not token:
            raise SecretBoxError("пустой шифротекст")
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise SecretBoxError(
                "не удалось расшифровать секрет: неверный мастер-ключ или повреждённые данные"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise SecretBoxError("не удалось расшифровать секрет") from exc
