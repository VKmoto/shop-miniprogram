"""Черновик заказа: подпись, подмена, срок жизни (без БД)."""
from __future__ import annotations

import time

from shop.services import agent_draft as d


def _payload() -> dict:
    return {
        "agent_id": 7,
        "items": [{"product_id": 1, "variant_id": 2, "qty": 3, "title": "Мёд (1 кг)",
                   "price": "900.00"}],
        "customer": {"name": "Тест", "phone": "+70000000000"},
        "delivery": {"kind": "pickup"},
        "note": "",
    }


def test_sign_and_verify_roundtrip():
    token = d.sign_draft(_payload())
    data = d.verify_draft(token)
    assert data is not None
    assert data["agent_id"] == 7
    assert data["items"][0]["qty"] == 3
    assert data["exp"] > int(time.time())


def test_tampered_token_rejected():
    token = d.sign_draft(_payload())
    data, _, mac = token.rpartition(".")
    forged = data + "x." + mac
    assert d.verify_draft(forged) is None
    assert d.verify_draft(token[:-4] + "0000") is None


def test_garbage_rejected():
    assert d.verify_draft("") is None
    assert d.verify_draft("нет-точки") is None
    assert d.verify_draft("abc.def") is None


def test_expired_rejected(monkeypatch):
    token = d.sign_draft(_payload())
    real = time.time
    monkeypatch.setattr(d.time, "time", lambda: real() + d.DRAFT_TTL_S + 5)
    assert d.verify_draft(token) is None
