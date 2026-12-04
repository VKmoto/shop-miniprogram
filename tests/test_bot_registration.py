"""Unit-тесты setup_bot: регистрация хендлеров и маршрутизация callback'а."""
from __future__ import annotations

from types import SimpleNamespace

from shop.bot import registration as reg
from shop.services import orders as orders_svc


class FakeDispatcher:
    def __init__(self):
        self.registered: dict[tuple[str, str], object] = {}

    def on(self, platform, kind, handler):
        self.registered[(platform, kind)] = handler


async def test_setup_bot_registers_all_events():
    disp = FakeDispatcher()
    reg.setup_bot(disp, database=object())
    for platform in ("telegram", "max"):
        for kind in ("started", "message", "callback"):
            assert (platform, kind) in disp.registered


async def test_callback_routing_owner(monkeypatch):
    """is_owner=True → уходит в owner-ветку (доказываем вызовом get_order,
    который дёргает только owner-логика)."""
    touched = {"owner": False}

    async def _get_order(session, number):
        touched["owner"] = True
        return None   # вернём None → owner ответит «Заказ не найден»
    monkeypatch.setattr(orders_svc, "get_order", _get_order)

    disp = FakeDispatcher()
    reg.setup_bot(disp, database=_fake_db())
    cb = disp.registered[("telegram", "callback")]

    upd = SimpleNamespace(kind="callback", platform="telegram", chat_id="c", user_id="1",
                          text="", data={"a": "appr", "n": "2026-000001"},
                          callback_id="cb", message_id="m", is_owner=True)

    class FakeApi:
        platform = "telegram"
        def __init__(self): self.answered = []
        async def answer_callback(self, cid, text=None, notification=None, buttons=None):
            self.answered.append(notification); return True
        async def edit_text(self, *a, **k): return True

    api = FakeApi()
    await cb(api, upd)
    assert touched["owner"] is True


# ------------------------------------------------------------------ fake db
from contextlib import asynccontextmanager


def _fake_db():
    class FakeDatabase:
        def session(self):
            @asynccontextmanager
            async def _cm():
                yield SimpleNamespace()
            return _cm()
    return FakeDatabase()
