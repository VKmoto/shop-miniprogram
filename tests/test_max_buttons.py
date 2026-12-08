"""Кнопка open_app в MAX: нужен БОТ, иначе MAX отклоняет всё сообщение.

Прод-инцидент: приветствие на кнопку «Начать» не приходило, в логе
`MAX: сообщение ... не отправлено: Field 'webApp' cannot be null` — кнопка
мини-аппа уходила с одной ссылкой, без `bot`, и MAX не мог её собрать.
"""
from shop.messengers.base import ButtonSpec
from shop.messengers.max import _attachment_for


def _buttons(rows):
    return _attachment_for(rows)["payload"]["buttons"]


def test_open_app_with_bot_is_kept():
    rows = [[ButtonSpec(kind="web_app", text="Открыть магазин",
                        url="https://max.ru/shop_bot?startapp=shop",
                        payload={"bot": "shop_bot"})]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "open_app"
    assert entry["bot"] == "shop_bot"
    assert entry["link"].startswith("https://max.ru/")


def test_open_app_with_bot_id_only_is_kept():
    rows = [[ButtonSpec(kind="web_app", text="Магазин", payload={"bot_id": "777"})]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "open_app" and entry["bot_id"] == "777"


def test_open_app_link_only_degrades_to_link():
    """Ссылки без бота MAX не принимает — отдаём обычную кнопку-ссылку."""
    rows = [[ButtonSpec(kind="web_app", text="Открыть магазин",
                        url="https://example.com/app?startapp=shop")]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "link"
    assert entry["url"].startswith("https://example.com/")


def test_open_app_without_anything_is_skipped():
    rows = [[ButtonSpec(kind="callback", text="Ок", payload={"act": "x"}),
             ButtonSpec(kind="web_app", text="Открыть магазин")]]
    assert [b["type"] for b in _buttons(rows)[0]] == ["callback"]


def test_link_without_url_is_skipped():
    rows = [[ButtonSpec(kind="link", text="Пустая", url="")]]
    assert _buttons(rows)[0] == []


def test_clipboard_button_maps_to_max_clipboard():
    rows = [[ButtonSpec(kind="clipboard", text="Скопировать код", copy_text="123456")]]
    entry = _buttons(rows)[0][0]
    assert entry["type"] == "clipboard"
    assert entry["payload"] == "123456"
