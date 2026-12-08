"""Маршрутизация колбэка «Войти с компьютера» — до разделения по роли.

Прод-баг: владелица (она же тестирует) нажимала кнопку и «визуально ничего не
происходило»: колбэк уходил в owner-ветку, которая про эту кнопку не знает.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from shop.bot import registration


def _upd(is_owner: bool, action: str):
    return SimpleNamespace(
        kind="callback", platform="max", chat_id="u:1", user_id="1", text="",
        data={"a": action}, callback_id="cb", message_id="m", is_owner=is_owner,
    )


@pytest.mark.parametrize("is_owner", [True, False])
async def test_weblogin_goes_to_buyer_handler_for_any_role(monkeypatch, is_owner):
    calls: list[str] = []

    async def fake_buyer(api, upd, *, database):
        calls.append("buyer")

    async def fake_owner(api, upd, *, database):
        calls.append("owner")

    monkeypatch.setattr(registration, "handle_buyer_callback", fake_buyer)
    monkeypatch.setattr(registration, "handle_owner_callback", fake_owner)

    await registration._dispatch_callback(
        None, _upd(is_owner, "weblogin"), database=object()
    )
    assert calls == ["buyer"]


@pytest.mark.parametrize("is_owner,expected", [(True, "owner"), (False, "buyer")])
async def test_other_actions_keep_role_routing(monkeypatch, is_owner, expected):
    calls: list[str] = []

    async def fake_buyer(api, upd, *, database):
        calls.append("buyer")

    async def fake_owner(api, upd, *, database):
        calls.append("owner")

    monkeypatch.setattr(registration, "handle_buyer_callback", fake_buyer)
    monkeypatch.setattr(registration, "handle_owner_callback", fake_owner)

    await registration._dispatch_callback(
        None, _upd(is_owner, "appr"), database=object()
    )
    assert calls == [expected]
