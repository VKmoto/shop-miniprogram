"""Unit-тесты хендлеров бота на ФЕЙКОВЫХ api/database (без сети и Postgres).

change_status / get_order / upsert_account / list_mine подменяем monkeypatch'ем на
соответствующих модулях — реальные репозитории и БД не трогаем.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shop.bot import buyer_handlers as bh
from shop.bot import owner_handlers as oh
from shop.bot import notify
from shop.domain.orders import IllegalTransition
from shop.kit.i18n import t
from shop.services import orders as orders_svc


# ------------------------------------------------------------------ fake api
class FakeApi:
    def __init__(self, platform="telegram", me_id="1", me_username="shop_bot"):
        self.platform = platform
        self._me = (me_id, me_username)
        self.answered: list[dict] = []
        self.edited: list[dict] = []
        self.sent: list[dict] = []

    async def answer_callback(self, callback_id, text=None, notification=None, buttons=None):
        self.answered.append({"callback_id": callback_id, "text": text,
                              "notification": notification})
        return True

    async def edit_text(self, chat_id, message_id, text, buttons=None):
        self.edited.append({"chat_id": chat_id, "message_id": message_id, "text": text})
        return True

    async def send_text(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return "m1"

    async def get_me(self):
        return self._me


class FakeSession:
    pass


class FakeDatabase:
    """Минимальный Database: только async session()-контекст-менеджер."""
    def session(self):
        @asynccontextmanager
        async def _cm():
            yield FakeSession()
        return _cm()


def _upd(is_owner=False, platform="telegram", action="appr", number="2026-000001", extra=None):
    data = {"a": action, "n": number}
    if extra:
        data.update(extra)
    return SimpleNamespace(
        kind="callback", platform=platform, chat_id="c1", user_id="42",
        text="", data=data, callback_id="cb1", message_id="m1", is_owner=is_owner,
    )


# ================================================================= owner
async def test_owner_reject_non_owner(monkeypatch):
    """Не владелица жмёт «Одобрить» → отказ, БЕЗ change_status."""
    called = {"change": False}

    async def _spy_change(*a, **k):
        called["change"] = True

    monkeypatch.setattr(orders_svc, "change_status", _spy_change)
    api = FakeApi()

    await oh.handle_owner_callback(api, _upd(is_owner=False), database=FakeDatabase())

    assert called["change"] is False
    assert api.edited == []
    assert len(api.answered) == 1
    assert "только продавцу" in api.answered[0]["notification"]


async def test_owner_approve(monkeypatch):
    """Владелица «Одобрить» → change_status(new→approved) + edit_text + тост."""
    order = SimpleNamespace(number="#2026-000001", status="approved",
                            total=Decimal("331.00"), customer_name="Мария",
                            customer_phone="", delivery={}, comment="",
                            source="miniapp", platform="telegram",
                            items=[SimpleNamespace(title_snap="Мёд", price_snap=Decimal("331.00"), qty=1)])
    calls: list[dict] = []

    async def _get_order(session, number):
        return order if number == "#2026-000001" else None

    async def _change(session, o, to_status, *, actor="owner", note=""):
        calls.append({"to": to_status, "actor": actor})
        o.status = to_status
        return o

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _change)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="appr"), database=FakeDatabase())

    assert calls == [{"to": "approved", "actor": "owner"}]
    assert api.answered[0]["notification"] == "Заказ одобрен"
    assert len(api.edited) == 1
    assert "Одобрен" in api.edited[0]["text"]


async def test_owner_reject(monkeypatch):
    order = SimpleNamespace(number="#2026-000001", status="cancelled",
                            total=Decimal("0"), customer_name="", customer_phone="",
                            delivery={}, comment="", source="", platform="",
                            items=[])
    calls: list[dict] = []

    async def _get_order(session, number):
        return order

    async def _change(session, o, to_status, *, actor="owner", note=""):
        calls.append(to_status)
        o.status = to_status
        return o

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _change)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="rej"), database=FakeDatabase())

    assert calls == ["cancelled"]
    assert api.answered[0]["notification"] == "Заказ отменён"


async def test_owner_illegal_transition(monkeypatch):
    """IllegalTransition → русский тост «Нельзя…», хендлер не падает, без edit_text."""
    async def _get_order(session, number):
        return SimpleNamespace(number="#2026-000001", status="done", total=Decimal("0"),
                               customer_name="", customer_phone="", delivery={},
                               comment="", source="", platform="", items=[])

    async def _raise(session, o, to_status, *, actor="owner", note=""):
        raise IllegalTransition("переход запрещён")

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _raise)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="appr"), database=FakeDatabase())

    assert api.edited == []
    assert api.answered[0]["notification"].startswith("Нельзя")


async def test_owner_unknown_action(monkeypatch):
    async def _get_order(session, number):
        raise AssertionError("не должен загружаться при неизвестном действии")
    monkeypatch.setattr(orders_svc, "get_order", _get_order)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="???"), database=FakeDatabase())
    assert api.answered[0]["notification"] == "Неизвестное действие"


async def test_owner_not_found(monkeypatch):
    async def _get_order(session, number):
        return None
    monkeypatch.setattr(orders_svc, "get_order", _get_order)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True), database=FakeDatabase())
    assert api.answered[0]["notification"] == "Заказ не найден"


async def test_owner_direct_status(monkeypatch):
    """a=="st" со статусом s→ перевод в него; невалидный s → «Неизвестное действие»."""
    order = SimpleNamespace(number="#2026-000001", status="shipped", total=Decimal("0"),
                            customer_name="", customer_phone="", delivery={}, comment="",
                            source="", platform="", items=[])
    calls: list[str] = []

    async def _get_order(session, number):
        return order

    async def _change(session, o, to_status, *, actor="owner", note=""):
        calls.append(to_status)
        o.status = to_status
        return o

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _change)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="st", extra={"s": "shipped"}),
                                   database=FakeDatabase())
    assert calls == ["shipped"]

    api2 = FakeApi()
    await oh.handle_owner_callback(api2, _upd(is_owner=True, action="st", extra={"s": "bogus"}),
                                   database=FakeDatabase())
    assert api2.answered[0]["notification"] == "Неизвестное действие"


async def test_owner_job_del_cancels(monkeypatch):
    """Кнопка напоминания «Удалить» (job_del) → отмена заказа (cancelled)."""
    order = SimpleNamespace(number="#2026-000001", status="cancelled", total=Decimal("0"),
                            customer_name="", customer_phone="", delivery={}, comment="",
                            source="", platform="", items=[])
    calls: list[str] = []

    async def _get_order(session, number):
        return order

    async def _change(session, o, to_status, *, actor="owner", note=""):
        calls.append(to_status)
        o.status = to_status
        return o

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _change)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="job_del"),
                                   database=FakeDatabase())
    assert calls == ["cancelled"]
    assert api.edited and "Отменён" in api.edited[0]["text"]


async def test_owner_job_msg_shows_contacts(monkeypatch):
    """Кнопка «Написать покупателю» (job_msg) → показать контакты, БЕЗ смены статуса."""
    order = SimpleNamespace(number="#2026-000001", status="approved", total=Decimal("0"),
                            customer_name="Иван", customer_phone="+79990000000",
                            delivery={"address": "Москва, ул. Мёдовая, 1"}, comment="",
                            source="", platform="telegram", items=[], account_id=None)
    changed = {"called": False}

    async def _get_order(session, number):
        return order

    async def _change(*a, **k):
        changed["called"] = True

    monkeypatch.setattr(orders_svc, "get_order", _get_order)
    monkeypatch.setattr(orders_svc, "change_status", _change)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=True, action="job_msg"),
                                   database=FakeDatabase())
    assert changed["called"] is False              # статус не двигаем
    assert len(api.edited) == 1
    text = api.edited[0]["text"]
    assert "Иван" in text and "+79990000000" in text and "Мёдовая" in text


async def test_owner_job_msg_non_owner_refused(monkeypatch):
    """Не владелица жмёт «Написать покупателю» → отказ, контакты не раскрываем."""
    async def _get_order(session, number):
        raise AssertionError("не должен загружаться для чужой руки")
    monkeypatch.setattr(orders_svc, "get_order", _get_order)

    api = FakeApi()
    await oh.handle_owner_callback(api, _upd(is_owner=False, action="job_msg"),
                                   database=FakeDatabase())
    assert api.edited == []
    assert "только продавцу" in api.answered[0]["notification"]


# ================================================================= buyer
async def test_started_sends_greeting_with_buttons():
    api = FakeApi(platform="telegram")
    upd = SimpleNamespace(kind="started", platform="telegram", chat_id="c9",
                          user_id="7", text="", data={}, callback_id=None,
                          message_id=None, is_owner=False)
    await bh.handle_started(api, upd, database=FakeDatabase())

    assert len(api.sent) == 1
    assert api.sent[0]["text"] == t("greeting.text")
    buttons = api.sent[0]["buttons"]
    texts = [b.text for row in buttons for b in row]
    assert any("магазин" in t.lower() for t in texts)
    assert any("мои заказы" in t.lower() for t in texts)


async def test_build_shop_button_telegram_is_webapp():
    api = FakeApi(platform="telegram")
    btn = await bh.build_shop_button(api)
    assert btn.kind == "web_app"
    assert "магазин" in btn.text.lower()


async def test_build_shop_button_max_uses_deeplink():
    """В MAX кнопка магазина — обычная ССЫЛКА на max.ru (не open_app).

    Так делает рабочий референс; open_app в MAX собирается не всегда и роняет
    всё сообщение («Field 'webApp' cannot be null»).
    """
    bh._ME_CACHE.clear()
    api = FakeApi(platform="max", me_username="my_shop_bot")
    btn = await bh.build_shop_button(api)
    assert btn.kind == "link"
    assert btn.url == "https://max.ru/my_shop_bot?startapp=shop"
    bh._ME_CACHE.clear()


async def test_buyer_mine_callback_with_orders(monkeypatch):
    rows = [
        SimpleNamespace(number="#2026-000001", status="approved", total=Decimal("331.00")),
        SimpleNamespace(number="#2026-000002", status="new", total=Decimal("50.00")),
    ]

    async def _upsert(session, *, platform, external_id, **kw):
        return SimpleNamespace(id=5, platform=platform, external_id=external_id)

    async def _list_mine(session, account_id):
        assert account_id == 5
        return rows

    monkeypatch.setattr(bh.account_repo, "upsert_account", _upsert)
    monkeypatch.setattr(orders_svc, "list_mine", _list_mine)

    api = FakeApi()
    upd = SimpleNamespace(kind="callback", platform="telegram", chat_id="c1", user_id="7",
                          text="", data={"a": "mine"}, callback_id="cb", message_id="m",
                          is_owner=False)
    await bh.handle_buyer_callback(api, upd, database=FakeDatabase())

    assert len(api.sent) == 1
    text = api.sent[0]["text"]
    assert "2026-000001" in text and "Одобрен" in text and "331.00" in text
    assert "2026-000002" in text and "Новый" in text


async def test_buyer_mine_callback_empty(monkeypatch):
    async def _upsert(session, *, platform, external_id, **kw):
        return SimpleNamespace(id=5)

    async def _list_mine(session, account_id):
        return []

    monkeypatch.setattr(bh.account_repo, "upsert_account", _upsert)
    monkeypatch.setattr(orders_svc, "list_mine", _list_mine)

    api = FakeApi()
    upd = SimpleNamespace(kind="callback", platform="telegram", chat_id="c1", user_id="7",
                          text="", data={"a": "mine"}, callback_id="cb", message_id="m",
                          is_owner=False)
    await bh.handle_buyer_callback(api, upd, database=FakeDatabase())
    assert "пока нет заказов" in api.sent[0]["text"].lower()


async def test_buyer_unknown_callback_rejected(monkeypatch):
    async def _upsert(session, *, platform, external_id, **kw):
        raise AssertionError("upsert не должен вызываться для неизвестной команды")
    monkeypatch.setattr(bh.account_repo, "upsert_account", _upsert)

    api = FakeApi()
    upd = SimpleNamespace(kind="callback", platform="telegram", chat_id="c1", user_id="7",
                          text="", data={"a": "nope"}, callback_id="cb", message_id="m",
                          is_owner=False)
    await bh.handle_buyer_callback(api, upd, database=FakeDatabase())
    assert api.sent == []
    assert "Нет такой команды" in api.answered[0]["notification"]
