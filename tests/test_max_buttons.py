"""Кнопка open_app в MAX не должна ронять отправку сообщения (регресс).

Прод-инцидент: владелица отправила фото в чат заказа, пуш покупателю упал с
400 «Field 'webApp' cannot be null» — у кнопки open_app не было ни ссылки,
ни username бота, и MAX отверг сообщение целиком.
"""
from shop.messengers.base import ButtonSpec
from shop.messengers.max import _attachment_for


def _buttons(rows):
    return _attachment_for(rows)["payload"]["buttons"]


def test_open_app_with_link_is_kept():
    rows = [[ButtonSpec(kind="web_app", text="Открыть чат",
                        url="https://max.ru/bot?startapp=chat-1")]]
    assert _buttons(rows)[0][0]["type"] == "open_app"
    assert _buttons(rows)[0][0]["link"].startswith("https://max.ru/")


def test_open_app_with_only_bot_is_kept():
    rows = [[ButtonSpec(kind="web_app", text="Магазин",
                        payload={"bot": "shop_bot"})]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "open_app" and entry["bot"] == "shop_bot"


def test_open_app_link_only_keeps_link():
    """По документации MAX у open_app достаточно одной ссылки (bot не нужен)."""
    rows = [[ButtonSpec(kind="web_app", text="Открыть чат",
                        url="https://example.com/app?startapp=chat-1")]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "open_app"
    assert entry["link"].startswith("https://example.com/")
    assert "bot" not in entry


def test_open_app_without_anything_is_skipped():
    """Ни ссылки, ни bot — кнопку выбрасываем, чтобы не ломать всё сообщение."""
    rows = [[ButtonSpec(kind="callback", text="Ок", payload={"act": "x"}),
             ButtonSpec(kind="web_app", text="Открыть чат")]]
    buttons = _buttons(rows)[0]
    assert [b["type"] for b in buttons] == ["callback"]


def test_link_without_url_is_skipped():
    rows = [[ButtonSpec(kind="link", text="Пустая", url="")]]
    assert _buttons(rows)[0] == []
