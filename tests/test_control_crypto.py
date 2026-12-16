"""Шифрование секретов управляющего контура (без сети и БД)."""
from __future__ import annotations

import pytest

from shop.control.crypto import SecretBox, SecretBoxError, generate_master_key


def test_encrypt_decrypt_roundtrip():
    key = generate_master_key()
    box = SecretBox(key)
    token = box.encrypt("123456:ABC-secret")
    assert token != "123456:ABC-secret"
    assert box.decrypt(token) == "123456:ABC-secret"


def test_wrong_key_fails():
    first = SecretBox(generate_master_key())
    second = SecretBox(generate_master_key())
    token = first.encrypt("секрет")
    with pytest.raises(SecretBoxError):
        second.decrypt(token)


def test_empty_key_fails():
    with pytest.raises(SecretBoxError):
        SecretBox("")

    with pytest.raises(SecretBoxError):
        SecretBox("not-a-fernet-key")


def test_from_env(monkeypatch):
    key = generate_master_key()
    monkeypatch.setenv("PLATFORM_MASTER_KEY", key)
    box = SecretBox.from_env()
    token = box.encrypt("hello")
    assert box.decrypt(token) == "hello"
    monkeypatch.delenv("PLATFORM_MASTER_KEY", raising=False)
    with pytest.raises(SecretBoxError):
        SecretBox.from_env()
