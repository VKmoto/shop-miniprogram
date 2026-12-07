"""Unit-тесты чистых builders уведомлений владельцу (без сети и БД)."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from shop.bot import notify


# ------------------------------------------------------------------ фикстуры
def _fake_order():
    """Order-подобный объект (SimpleNamespace) со снапшот-позициями."""
    item1 = SimpleNamespace(title_snap="Мёд гречишный 500г",
                            price_snap=Decimal("180.00"), qty=1)
    item2 = SimpleNamespace(title_snap="Пастила яблочная",
                            price_snap=Decimal("75.50"), qty=2)
    return SimpleNamespace(
        number="#2026-000001", status="new",
        customer_name="Мария", customer_phone="+7 900 000-00-00",
        total=Decimal("331.00"),
        items=[item1, item2],
        delivery={"address": "Москва, ул. Садовая, 1", "comment": "позвонить заранее"},
        comment="", source="miniapp", platform="telegram",
    )


# ------------------------------------------------------------------ snapshot
def test_snapshot_basic_fields():
    snap = notify.order_snapshot_from_order(_fake_order())
    assert snap["number"] == "#2026-000001"
    assert snap["customer_name"] == "Мария"
    assert snap["total"] == "331.00"          # строка money(), не float
    assert snap["status_label"] == "Новый"
    assert snap["items"][0]["price_snap"] == "180.00"
    assert snap["items"][0]["qty"] == 1
    assert isinstance(snap["items"][0]["qty"], int)
    assert snap["items"][1]["price_snap"] == "75.50"


def test_snapshot_handles_missing_items_and_status():
    order = SimpleNamespace(number="#2026-000009", status="unknown_status",
                            total=None, customer_name="", customer_phone="",
                            delivery=None, comment="", source="", platform="")
    snap = notify.order_snapshot_from_order(order)
    assert snap["items"] == []
    assert snap["total"] == "0.00"
    assert snap["status_label"] == "unknown_status"   # фолбэк на сырую строку


# ------------------------------------------------------------------ текст
def test_owner_order_text_contains_key_data():
    snap = notify.order_snapshot_from_order(_fake_order())
    text = notify.build_owner_order_text(snap)
    assert "2026-000001" in text
    assert "Мария" in text
    assert "+7 900 000-00-00" in text
    assert "331.00" in text
    assert "Мёд гречишный 500г ×1" in text
    assert "Пастила яблочная ×2" in text
    assert "Москва, ул. Садовая, 1" in text
    assert "позвонить заранее" in text
    assert "miniapp" in text


def test_owner_order_text_no_address_still_builds():
    snap = notify.order_snapshot_from_order(_fake_order())
    snap["delivery"] = {}
    snap["customer_phone"] = ""
    text = notify.build_owner_order_text(snap)
    assert "Адрес" not in text
    assert "Мария" in text
    assert "Итого: 331.00" in text


# ------------------------------------------------------------------ кнопка «Открыть чат»
class _FakeApi:
    """Фейк адаптера: get_me (для MAX-кнопки) + запись send_text."""
    platform = "telegram"

    def __init__(self, *, username="shop_bot", platform="telegram"):
        self._username = username
        self.platform = platform
        self.sent: list[dict] = []

    async def get_me(self):
        return ("12345", self._username)

    async def send_text(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return "m"


async def test_open_chat_button_telegram_deeplink():
    notify._ME_CACHE.clear()
    btn = await notify.build_open_chat_button("telegram", "#2026-000001")
    assert btn.kind == "web_app"
    assert btn.text  # не пустая подпись «Открыть чат»
    # Deep-link на чат заказа: startapp=chat-<номер без #>.
    assert "startapp=chat-2026-000001" in btn.url
    assert btn.url.startswith(notify.config.WEBHOOK_URL.rstrip("/"))


async def test_open_chat_button_max_uses_getme():
    notify._ME_CACHE.clear()
    api = _FakeApi(username="healthy_shop_bot", platform="max")
    btn = await notify.build_open_chat_button("max", "#2026-000042", api=api)
    assert btn.kind == "web_app"
    assert "max.ru/healthy_shop_bot" in btn.url
    assert "startapp=chat-2026-000042" in btn.url
    assert btn.payload.get("bot") == "healthy_shop_bot"


async def test_open_chat_button_max_caches_getme():
    """get_me дёргается один раз на платформу (ленивый кэш), а не на каждую кнопку."""
    notify._ME_CACHE.clear()
    calls = {"n": 0}

    class _CountingApi(_FakeApi):
        async def get_me(self):
            calls["n"] += 1
            return ("1", "cached_bot")

    api = _CountingApi(platform="max")
    await notify.build_open_chat_button("max", "#1", api=api)
    await notify.build_open_chat_button("max", "#2", api=api)
    assert calls["n"] == 1


async def test_open_chat_button_max_without_username_falls_back_to_link():
    """get_me не дал username → кнопка-ссылка на мини-апп.

    Прод-баг: open_app без link/bot MAX отвергает целиком
    («Field 'webApp' cannot be null»), и пуш «ответили в чате» не доходил.
    """
    notify._ME_CACHE.clear()
    api = _FakeApi(username="", platform="max")
    btn = await notify.build_open_chat_button("max", "#2026-000007", api=api)
    assert btn.kind == "link"
    assert "startapp=chat-2026-000007" in btn.url
    assert btn.url.startswith(notify.config.WEBHOOK_URL.rstrip("/"))


async def test_open_chat_button_max_empty_getme_not_cached():
    """Пустой ответ get_me не кэшируем: иначе бот навсегда останется без username."""
    notify._ME_CACHE.clear()
    empty = _FakeApi(username="", platform="max")
    await notify.build_open_chat_button("max", "#1", api=empty)
    assert "max" not in notify._ME_CACHE
    # следующая попытка спрашивает get_me заново и получает рабочую кнопку
    good = _FakeApi(username="healthy_shop_bot", platform="max")
    btn = await notify.build_open_chat_button("max", "#2", api=good)
    assert btn.kind == "web_app" and btn.payload.get("bot") == "healthy_shop_bot"


async def test_open_chat_rows_pass_validation():
    notify._ME_CACHE.clear()
    rows = await notify.build_open_chat_rows("telegram", "#2026-000001")
    assert len(rows) == 1 and len(rows[0]) == 1     # одна кнопка в одном ряду
    assert rows[0][0].kind == "web_app"


async def test_send_notification_uses_sender_with_open_chat():
    """Внедряемый sender получает готовый текст + валидную web_app-кнопку."""
    notify._ME_CACHE.clear()
    captured = {}

    async def _sender(buttons, text):
        captured["buttons"] = buttons
        captured["text"] = text

    ok = await notify.send_notification(
        None, platform="telegram", chat_id="1", text="Привет",
        order_number="#2026-000007", sender=_sender,
    )
    assert ok is True
    assert captured["text"] == "Привет"
    btn = captured["buttons"][0][0]
    assert btn.kind == "web_app"
    assert "startapp=chat-2026-000007" in btn.url


async def test_notify_chat_reply_picks_key_by_audience():
    notify._ME_CACHE.clear()
    texts = {}

    async def _sender(buttons, text):
        texts["last"] = text

    await notify.notify_chat_reply(
        None, platform="telegram", chat_id="1", order_number="#2026-000009",
        to_owner=True, sender=_sender,
    )
    owner_text = texts["last"]
    await notify.notify_chat_reply(
        None, platform="telegram", chat_id="2", order_number="#2026-000009",
        to_owner=False, sender=_sender,
    )
    buyer_text = texts["last"]
    # Оба содержат номер, но тексты разные (владелице vs покупателю).
    assert "#2026-000009" in owner_text and "#2026-000009" in buyer_text
    assert owner_text != buyer_text


# ------------------------------------------------------------------ номер
def test_number_helpers():
    assert notify._bare("#2026-000001") == "2026-000001"
    assert notify._bare("2026-000001") == "2026-000001"
    assert notify._full_number("2026-000001") == "#2026-000001"
    assert notify._full_number("#2026-000001") == "#2026-000001"


# ------------------------------------------------------------------ owner_chat_id
def test_owner_chat_id_platforms():
    assert notify.owner_chat_id("telegram") == str(notify.config.TELEGRAM_OWNER_ID)
    assert notify.owner_chat_id("max").startswith("u:")
