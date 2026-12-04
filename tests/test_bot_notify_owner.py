"""Unit-тесты notify_owner: загрузка заказа, отправка через sender / submit_notify /
fallback. Сеть НЕ трогаем: для fallback подменяем адаптер фейком."""
from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shop.bot import notify
from shop.services import orders as orders_svc


def _order():
    return SimpleNamespace(
        number="#2026-000001", status="new",
        customer_name="Мария", customer_phone="+7 900",
        total=Decimal("331.00"),
        items=[SimpleNamespace(title_snap="Мёд", price_snap=Decimal("331.00"), qty=1)],
        delivery={"address": "ул. Садовая, 1"}, comment="", source="miniapp", platform="telegram",
    )


class FakeDatabase:
    def session(self):
        @asynccontextmanager
        async def _cm():
            yield SimpleNamespace()
        return _cm()


@pytest.fixture(autouse=True)
def _patch_get_order(monkeypatch):
    async def _get(session, number):
        return _order() if number == "#2026-000001" else None
    monkeypatch.setattr(orders_svc, "get_order", _get)


async def test_notify_owner_uses_injected_sender():
    sent: list[dict] = []

    async def _sender(buttons, text):
        sent.append({"buttons": buttons, "text": text})

    ok = await notify.notify_owner(
        dispatcher=object(), database=FakeDatabase(),
        platform="telegram", order_number="2026-000001", sender=_sender,
    )
    assert ok is True
    assert len(sent) == 1
    assert "331.00" in sent[0]["text"]
    assert "2026-000001" in sent[0]["text"]
    # Кнопки пришли и валидны по байтам.
    rows = sent[0]["buttons"]
    assert rows[0][0].callback_data()


async def test_notify_owner_not_found(monkeypatch):
    async def _get(session, number):
        return None
    monkeypatch.setattr(orders_svc, "get_order", _get)

    called = False

    async def _sender(buttons, text):
        nonlocal called
        called = True

    ok = await notify.notify_owner(
        dispatcher=object(), database=FakeDatabase(),
        platform="telegram", order_number="2026-999999", sender=_sender,
    )
    assert ok is False
    assert called is False


async def test_notify_owner_uses_submit_notify():
    """Если у dispatcher есть submit_notify — используем его, НЕ создаём адаптер."""
    captured: dict = {}

    class FakeApi:
        async def send_text(self, chat_id, text, buttons=None):
            captured["chat_id"] = chat_id
            captured["text"] = text
            return "m"

    class FakeDispatcher:
        def submit_notify(self, platform, fn):
            captured["platform"] = platform
            # Сохраним корутину fn(api): выполним её ниже (эмуляция run_until_complete
            # в loop воркера) — await здесь, чтобы не запускать вложенный loop.
            captured["coro"] = fn(FakeApi())
            return True

    ok = await notify.notify_owner(
        dispatcher=FakeDispatcher(), database=FakeDatabase(),
        platform="telegram", order_number="2026-000001",
    )
    assert ok is True
    assert captured["platform"] == "telegram"
    await captured["coro"]
    assert str(notify.config.TELEGRAM_OWNER_ID) == captured["chat_id"]
    assert "331.00" in captured["text"]


async def test_notify_owner_fallback_temp_adapter(monkeypatch):
    """Нет sender и нет submit_notify → fallback создаёт временный адаптер (в том же
    loop) и вызывает send_text + close. Адаптер подменяем фейком (без сети)."""
    events: list[str] = []

    class FakeTGAdapter:
        async def send_text(self, chat_id, text, buttons=None):
            events.append(f"send:{chat_id}")
            return "m"
        async def close(self):
            events.append("close")

    import shop.messengers.telegram as tg
    monkeypatch.setattr(tg, "TelegramAdapter", lambda: FakeTGAdapter())

    ok = await notify.notify_owner(
        dispatcher=object(), database=FakeDatabase(),
        platform="telegram", order_number="2026-000001",
    )
    assert ok is True
    assert events == [f"send:{notify.config.TELEGRAM_OWNER_ID}", "close"]
