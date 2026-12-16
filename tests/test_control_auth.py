"""Unit-тесты аутентификации панели (без сети и БД)."""
from __future__ import annotations

from shop.control.auth import (
    generate_totp_secret,
    hash_password,
    totp_code,
    totp_uri,
    verify_password,
    verify_totp,
)


def test_password_hash_roundtrip():
    encoded = hash_password("s3cret-password")
    assert encoded.startswith("scrypt$")
    assert verify_password("s3cret-password", encoded) is True
    assert verify_password("wrong", encoded) is False
    assert encoded != hash_password("s3cret-password")


def test_password_too_short():
    import pytest
    with pytest.raises(ValueError):
        hash_password("short")


def test_totp():
    secret = generate_totp_secret()
    code = totp_code(secret, when=1_800_000_000)
    assert verify_totp(secret, code, when=1_800_000_000) is True
    assert verify_totp(secret, code, when=1_800_000_000 + 30) is True
    assert verify_totp(secret, "000000", when=1_800_000_000) is False
    assert verify_totp(secret, code, when=1_800_000_000 + 90) is False


def test_totp_uri():
    uri = totp_uri("admin", "ABCDEF", issuer="AikeyBot")
    assert uri.startswith("otpauth://totp/")
    assert "secret=ABCDEF" in uri
    assert "issuer=AikeyBot" in uri
