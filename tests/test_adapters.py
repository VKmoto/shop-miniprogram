"""Адаптеры: кнопки, нормализация событий, лимиты — без сети."""
import json

import pytest

from shop.messengers.base import (
    ButtonError,
    ButtonSpec,
    validate_rows,
)
from shop.messengers.max import _attachment_for, _route, extract_message_id


# ---------------- кнопки: базовые правила ----------------

def cb(text, **payload):
    return ButtonSpec(kind="callback", text=text, payload=payload)


def test_button_limits_rows():
    row = [cb("b", a=i) for i in range(8)]
    with pytest.raises(ButtonError):
        validate_rows([row])


def test_button_limits_interactive_per_row():
    row = [
        ButtonSpec(kind="link", text=str(i), url=f"https://x/{i}") for i in range(4)
    ]
    with pytest.raises(ButtonError):
        validate_rows([row])


def test_button_callback_data_64_bytes():
    big = cb("x", data="д" * 40)   # 1 байт * 40 + JSON overhead, гарантированно >64
    with pytest.raises(ButtonError):
        big.callback_data()


def test_empty_row_rejected():
    with pytest.raises(ButtonError):
        validate_rows([[]])


# ---------------- MAX: сборка inline_keyboard ----------------

def test_max_attachment_all_kinds():
    rows = [
        [cb("ок", a=1),
         ButtonSpec(kind="link", text="открыть", url="https://max.ru/bot?startapp=x"),
         ButtonSpec(kind="web_app", text="магазин", url="https://bot/app",
                    payload={"bot": "shop_bot"}),
         ButtonSpec(kind="request_contact", text="контакт")],
    ]
    att = _attachment_for(rows)
    assert att["type"] == "inline_keyboard"
    buttons = att["payload"]["buttons"][0]
    assert buttons[0] == {"type": "callback", "text": "ок", "payload": '{"a":1}'}
    assert buttons[1]["type"] == "link" and buttons[1]["url"].startswith("https://")
    assert buttons[2]["type"] == "open_app" and buttons[2]["bot"] == "shop_bot"
    assert buttons[3]["type"] == "request_contact"


def test_max_chat_user_routing():
    assert _route("123") == {"chat_id": "123"}
    assert _route("u:456") == {"user_id": "456"}


def test_extract_message_id_variants():
    assert extract_message_id({"message": {"body": {"mid": "m1"}}}) == "m1"
    assert extract_message_id({"message": {"mid": "m2"}}) == "m2"
    assert extract_message_id({"mid": "m3"}) == "m3"
    assert extract_message_id({}) is None
    assert extract_message_id(None) is None


# ---------------- MAX: нормализация событий ----------------

def test_max_normalize_message_created():
    from shop.messengers.max import MaxAdapter

    adapter = MaxAdapter.__new__(MaxAdapter)   # без токена: normalize — чистая функция
    raw = {"event_type": "message_created",
           "message": {"chat_id": 777,
                       "body": {"mid": "mid-1", "text": "куплю велосипед"},
                       "sender": {"user": {"user_id": 1001}}}}
    upd = adapter.normalize_update(raw)
    assert upd.kind == "message" and upd.platform == "max"
    assert upd.text == "куплю велосипед" and upd.message_id == "mid-1"
    assert upd.user_id == "1001" and not upd.is_owner


def test_max_normalize_direct_dialog_becomes_user_route():
    from shop.messengers.max import MaxAdapter

    adapter = MaxAdapter.__new__(MaxAdapter)
    # В личном диалоге chat_id == user_id — должен получиться маршрут u:
    raw = {"event_type": "message_created",
           "message": {"chat_id": 1001, "body": {"mid": "m", "text": "hi"},
                       "sender": {"user": {"user_id": 1001}}}}
    upd = adapter.normalize_update(raw)
    assert upd.chat_id == "u:1001"


def test_max_normalize_callback_json_payload():
    from shop.messengers.max import MaxAdapter

    adapter = MaxAdapter.__new__(MaxAdapter)
    raw = {"event_type": "message_callback",
           "callback": {"callback_id": "c1", "user_id": 1001, "chat_id": 5,
                        "mid": "m9", "payload": '{"act":"approve","order":42}'}}
    upd = adapter.normalize_update(raw)
    assert upd.kind == "callback" and upd.data == {"act": "approve", "order": 42}
    assert upd.callback_id == "c1"


def test_max_normalize_broken_payload_no_crash():
    from shop.messengers.max import MaxAdapter

    adapter = MaxAdapter.__new__(MaxAdapter)
    raw = {"event_type": "message_callback",
           "callback": {"callback_id": "c", "user_id": 1, "payload": "не json"}}
    upd = adapter.normalize_update(raw)
    assert upd.data == {"raw": "не json"}


def test_max_normalize_started_and_unknown():
    from shop.messengers.max import MaxAdapter

    adapter = MaxAdapter.__new__(MaxAdapter)
    started = adapter.normalize_update({"event_type": "bot_started",
                                        "user": {"user_id": 42}})
    assert started.kind == "started" and started.chat_id == "u:42"
    # MAX присылает и user_id, и chat_id в bot_started — chat_id важнее:
    # по нему реально уходит ответ (личный диалог с ботом).
    started2 = adapter.normalize_update({"event_type": "bot_started",
                                         "user": {"user_id": 42},
                                         "chat_id": "9000"})
    assert started2.chat_id == "9000"
    # совсем без chat_id и user_id — отправлять некуда, chat_id остаётся пустым
    assert adapter.normalize_update({"event_type": "bot_added"}).chat_id == ""
    assert adapter.normalize_update({"event_type": "chat_title_changed"}) is None


# ---------------- Telegram: нормализация ----------------

def test_tg_normalize_message_and_callback():
    from shop.messengers.telegram import TelegramAdapter

    adapter = TelegramAdapter.__new__(TelegramAdapter)
    msg = adapter.normalize_update({"message": {
        "message_id": 5, "text": "привет",
        "chat": {"id": -1001}, "from": {"id": 7}}})
    assert msg.kind == "message" and msg.chat_id == "-1001" and msg.user_id == "7"

    cq = adapter.normalize_update({"callback_query": {
        "id": "cq1", "data": '{"act":"cancel","order":3}',
        "from": {"id": 7}, "message": {"message_id": 5, "chat": {"id": 9}}}})
    assert cq.kind == "callback" and cq.data["act"] == "cancel"
    assert cq.callback_id == "cq1" and cq.message_id == "5"


def test_tg_button_conversion():
    from aiogram.types import InlineKeyboardMarkup

    from shop.messengers.telegram import _markup

    rows = [[cb("одобрить", act="approve", order=3),
             ButtonSpec(kind="web_app", text="магазин", url="https://shop/app")]]
    kb = _markup(rows)
    assert isinstance(kb, InlineKeyboardMarkup)
    btn = kb.inline_keyboard[0][0]
    payload = json.loads(btn.callback_data)
    assert payload == {"act": "approve", "order": 3}
    assert len(btn.callback_data.encode()) <= 64
    assert kb.inline_keyboard[0][1].web_app.url == "https://shop/app"
