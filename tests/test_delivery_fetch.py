"""Поведение _fetch_json: антибот-фильтр (417/403) и понятные ошибки.

Прод-случай: Почта России с адресов Amvera отвечала 417 «Expectation Failed»,
мини-апп показывал «сервис ответил 417» без деталей. Теперь при 417/403
делается повторная попытка с браузерными заголовками, а текст ответа попадает
в сообщение и в лог.
"""
from __future__ import annotations

import pytest

from shop.services import delivery


class _Resp:
    def __init__(self, status: int, body: str):
        self.status = status
        self._body = body

    async def text(self) -> str:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        return None


class _Session:
    """Отдаёт заранее заданные ответы по очереди и запоминает заголовки."""

    def __init__(self, answers: list[tuple[int, str]]):
        self._answers = list(answers)
        self.headers: list[dict] = []

    def request(self, method, url, **kwargs):
        self.headers.append(dict(kwargs.get("headers") or {}))
        status, body = self._answers.pop(0)
        return _Resp(status, body)


async def test_417_retries_with_browser_headers():
    session = _Session([(417, "Expectation Failed"), (200, '{"ok": true}')])
    data = await delivery._fetch_json(
        session, "POST", "https://example/p", json={}, headers={"User-Agent": "x"},
        retry_browser_headers=True,
    )
    assert data == {"ok": True}
    assert len(session.headers) == 2
    # во второй попытке появился браузерный UA (первый был наш собственный)
    assert session.headers[1]["User-Agent"] != "x"
    assert "Accept" in session.headers[1]


async def test_404_does_not_retry():
    session = _Session([(404, "not found")])
    with pytest.raises(delivery.DeliveryLookupError) as ei:
        await delivery._fetch_json(
            session, "GET", "https://example/p", retry_browser_headers=True,
        )
    assert len(session.headers) == 1
    assert "404" in str(ei.value)


async def test_error_body_is_not_in_user_message():
    """Тело ответа (HTML антибот-страницы) не должно попадать в текст ошибки.

    Прод-баг: в подписи под полем выводился весь HTML Почты — «поехала» разметка.
    Тело живёт только в exc.detail (уходит в лог).
    """
    html = "<!DOCTYPE html><html><head><link href=\"data:image/png;base64,AAA\">"
    session = _Session([(417, html), (417, html)])
    with pytest.raises(delivery.DeliveryLookupError) as ei:
        await delivery._fetch_json(
            session, "POST", "https://example/p", retry_browser_headers=True,
            headers={"User-Agent": "x"},
        )
    # короткий человеческий текст — без разметки
    assert str(ei.value) == "сервис ответил 417"
    assert "<" not in str(ei.value)
    # подробности сохранены для лога
    assert "DOCTYPE" in ei.value.detail


async def test_non_json_200_is_reported():
    session = _Session([(200, "<html>not json</html>")])
    with pytest.raises(delivery.DeliveryLookupError):
        await delivery._fetch_json(session, "GET", "https://example/p")
