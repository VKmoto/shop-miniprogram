"""Unit-тесты слоя reminder: чистые builders + оркестратор run_reminders.

Сеть и Postgres НЕ трогаем: БД — фейк с заранее заданными строками,
dispatcher — фейк, пишущий вызовы submit_notify.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from shop.jobs import reminder
from shop.jobs.reminder import (
    ACTION_DEL,
    ACTION_MSG,
    build_reminder_buttons,
    build_reminder_text,
    run_reminders,
)


# ------------------------------------------------------------------ фейки
def _order(*, number="#2026-000007", status="approved", days_old=10,
           name="Мария", phone="+7 900 000-00-00", total="331.00", platform="telegram"):
    created = datetime.now(dt_timezone.utc) - timedelta(days=days_old)
    return SimpleNamespace(
        number=number, status=status,
        customer_name=name, customer_phone=phone, total=total, platform=platform,
        last_activity_at=created, created_at=created,
        account_id=42,
    )


class FakeResult:
    def __init__(self, rows):
        self._rows = rows
    def all(self):
        return self._rows


class FakeSession:
    def __init__(self, rows, captured):
        self._rows = rows
        self.captured = captured
    async def execute(self, stmt):
        self.captured.append(stmt)   # для проверки SQL-фильтра
        return FakeResult(self._rows)


class FakeDatabase:
    def __init__(self, rows):
        self.rows = rows
        self.captured: list = []
    def session(self):
        captured = self.captured
        rows = self.rows
        @asynccontextmanager
        async def _cm():
            yield FakeSession(rows, captured)
        return _cm()


class FakeApi:
    def __init__(self):
        self.calls: list[dict] = []
    async def send_text(self, chat_id, text, buttons=None):
        self.calls.append({"chat_id": chat_id, "text": text, "buttons": buttons})
        return "m"


class FakeDispatcher:
    def __init__(self):
        self.calls: list[dict] = []
    def submit_notify(self, platform, fn):
        api = FakeApi()
        self.calls.append({"platform": platform, "fn": fn, "api": api})
        return True


# ------------------------------------------------------------------ builders (чистые)
def test_build_reminder_text_basic_hours():
    snap = {
        "number": "#2026-000007", "status": "approved",
        "customer_name": "Мария", "customer_phone": "+7 900",
        "total": "331.00", "platform": "telegram",
    }
    text = build_reminder_text(snap, 5, "hours")
    assert "не ответили" in text.lower()
    assert "#2026-000007" in text
    assert "Одобрен" in text            # человекочитаемый лейбл статуса
    assert "5 часов" in text            # склонение часов
    assert "Мария" in text
    assert "331.00" in text


def test_build_reminder_text_days_unit():
    """Единицу выбирает владелица — дни тоже работают (не только часы)."""
    snap = {"number": "#1", "status": "approved"}
    assert "3 дня" in build_reminder_text(snap, 3, "days")
    assert "5 дней" in build_reminder_text(snap, 5, "days")


def test_build_reminder_text_hours_declension():
    assert "1 час" in build_reminder_text({"number": "#1", "status": "approved"}, 1, "hours")
    assert "2 часа" in build_reminder_text({"number": "#1", "status": "approved"}, 2, "hours")
    assert "11 часов" in build_reminder_text({"number": "#1", "status": "approved"}, 11, "hours")


def test_build_reminder_text_days_declension():
    text = build_reminder_text({"number": "#1", "status": "approved"}, 1, "days")
    assert "1 день" in text
    text = build_reminder_text({"number": "#1", "status": "approved"}, 2, "days")
    assert "2 дня" in text


def test_build_reminder_buttons_payloads_and_bytes():
    rows = build_reminder_buttons("#2026-000007", username="maria_k", platform="telegram")
    actions = {b.payload["a"]: b.payload["n"] for b in rows[0]}
    assert actions[ACTION_DEL] == "2026-000007"   # номер без ведущего #
    assert actions[ACTION_MSG] == "2026-000007"
    # callback_data обязан уложиться в лимит TG (проверку бросает ButtonSpec).
    for b in rows[0]:
        assert b.callback_data()
    # ссылка на профиль покупателя — отдельным рядом.
    assert rows[1][0].kind == "link"
    assert "t.me/maria_k" in rows[1][0].url


def test_build_reminder_buttons_no_username_no_link():
    rows = build_reminder_buttons("#2026-000007")
    assert len(rows) == 1   # только ряд действий, без ссылки


def test_build_reminder_buttons_max_profile_link():
    rows = build_reminder_buttons("#1", username="ivan", platform="max")
    assert "max.ru/ivan" in rows[1][0].url


# ------------------------------------------------------------------ оркестратор
async def test_run_reminders_stale_sends_one():
    rows = [(_order(days_old=10), "maria_k")]
    db = FakeDatabase(rows)
    disp = FakeDispatcher()

    sent = await run_reminders(disp, db, value=3, unit="days")
    assert sent == 1
    assert disp.calls and disp.calls[0]["platform"] == "telegram"

    api = disp.calls[0]["api"]
    await disp.calls[0]["fn"](api)
    assert len(api.calls) == 1
    body = api.calls[0]["text"]
    assert "#2026-000007" in body
    assert "Мария" in body
    assert "дней" in body          # единица «дни» дошла до текста
    # кнопки ушли вместе с текстом
    assert api.calls[0]["buttons"][0][0].payload["a"] == ACTION_DEL


async def test_run_reminders_none_when_empty():
    db = FakeDatabase([])
    disp = FakeDispatcher()
    sent = await run_reminders(disp, db, value=3, unit="days")
    assert sent == 0
    assert disp.calls == []


async def test_run_reminders_sql_filters_status_and_chat():
    """Проверяем, что запрос фильтрует по статусу и по якорю чата (без PG)."""
    db = FakeDatabase([])
    await run_reminders(FakeDispatcher(), db, value=3, unit="days")
    assert db.captured, "session.execute не вызывался"
    sql = str(db.captured[0].compile(compile_kwargs={"literal_binds": True})).lower()
    assert "order_messages" in sql              # якорь/ответ — из таблицы чата
    assert "orders.created_at" in sql           # коалесц-якорь по созданию заказа
    assert "approved" in sql and "new" in sql   # REMINDER_STATUSES входит
    # исполненные/отменённые напоминаний НЕ получают
    assert "completed" not in sql and "cancelled" not in sql
