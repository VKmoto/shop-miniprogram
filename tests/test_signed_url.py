"""Подписанные URL для фото чата (shop.kit.signed_url) — без сети и БД.

Проверяем главное свойство безопасности: без правильного токена ссылку не подделать,
а id сообщений (последовательные) нельзя перебрать «вслепую».
"""
from __future__ import annotations

from shop.kit import signed_url


def test_sign_verify_round_trip():
    token = signed_url.sign_photo_token(42, "telegram")
    assert signed_url.verify_photo_token(42, "telegram", token) is True


def test_wrong_token_rejected():
    assert signed_url.verify_photo_token(42, "telegram", "deadbeef") is False
    assert signed_url.verify_photo_token(42, "telegram", "") is False


def test_token_bound_to_message_id():
    token = signed_url.sign_photo_token(42, "telegram")
    # другой id — другой токен, подставить чужой нельзя
    assert signed_url.verify_photo_token(43, "telegram", token) is False


def test_token_bound_to_platform():
    token = signed_url.sign_photo_token(42, "telegram")
    assert signed_url.verify_photo_token(42, "max", token) is False


def test_photo_url_contains_path_and_token():
    url = signed_url.photo_url(7, "max")
    assert url.startswith("/api/chat/photo/7?p=max&t=")
    token = url.rsplit("t=", 1)[1]
    assert signed_url.verify_photo_token(7, "max", token) is True
