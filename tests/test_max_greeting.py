"""Кнопки приветствия: MAX открывает мини-апп ССЫЛКОЙ, а не open_app.

Прод-история: кнопка «Начать» присылает bot_started, бот отвечает — но MAX
отклонял сообщение целиком: «Field 'webApp' cannot be null». open_app в MAX
собирается не всегда; рабочий референс (city-marketplace-bot) открывает мини-апп
обычной кнопкой-ссылкой `https://max.ru/<бот>?startapp=...`. Так и делаем.
"""
from __future__ import annotations

from shop.bot import buyer_handlers as bh


class _FakeApi:
    def __init__(self, platform: str = "max", username: str = "shop_bot"):
        self.platform = platform
        self._username = username
        self.sent: list[dict] = []

    async def get_me(self):
        return ("1", self._username)

    async def send_text(self, chat_id, text, buttons=None):
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return "m"


def _kinds(rows):
    return [[b.kind for b in row] for row in rows]


async def test_max_shop_button_is_plain_link():
    """MAX: мини-апп открывается ссылкой max.ru?startapp=…, без open_app."""
    bh._ME_CACHE.clear()
    btn = await bh.build_shop_button(_FakeApi("max"))
    assert btn.kind == "link"
    assert btn.url == "https://max.ru/shop_bot?startapp=shop"
    assert btn.payload == {}


async def test_max_greeting_has_link_and_no_web_app():
    bh._ME_CACHE.clear()
    rows = await bh.build_greeting_buttons(_FakeApi("max"))
    assert _kinds(rows)[0][0] == "link"                 # «Открыть магазин»
    assert _kinds(rows)[0][1] == "callback"             # «Мои заказы»
    assert _kinds(rows)[1][0] == "callback"             # «Войти с компьютера»
    assert "web_app" not in [k for row in _kinds(rows) for k in row]


async def test_telegram_greeting_keeps_web_app():
    bh._ME_CACHE.clear()
    rows = await bh.build_greeting_buttons(_FakeApi("telegram"))
    assert _kinds(rows) == [["web_app", "callback"]]


async def test_max_shop_button_without_username_goes_to_web():
    bh._ME_CACHE.clear()
    btn = await bh.build_shop_button(_FakeApi("max", username=""))
    assert btn.kind == "link" and btn.url.endswith("/app?startapp=shop")
