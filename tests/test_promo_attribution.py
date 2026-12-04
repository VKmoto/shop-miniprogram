"""Регресс-тесты атрибуции промо (Этап 8, интеграционный шов promo→source).

Закрывают то, что промо-тесты не видят: start_param из ПОДПИСАННОГО initData
доходит до Order.source на сервере (фронт его не передаёт, подделать нельзя).

1) ЧИСТЫЕ юниты (всегда) — _verify_init_data возвращает start_param, Authed его
   несёт; tamper-защита (подмена start_param ломает подпись). Ловят регресс
   сигнатуры 5-tuple, которую я ввёл в handlers._verify_init_data.
2) Асинхронные (без PG) — хендлер checkout прокидывает source в orders_svc.checkout:
   активный промо-код → source = promo_<код>; иначе → "miniapp".
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from shop import config
from shop.api import handlers as H
from shop.api.dispatcher import DISPATCHER_KEY
from shop.api.handlers import _verify_init_data, Authed
from shop.kit.miniapp import MiniAppAuthError

TG_TOKEN = config.TELEGRAM_BOT_TOKEN


def sign(user_id: int, token: str, *, start_param: str | None = None) -> str:
    """Валидная initData (алгоритм TG/MAX общий); start_param включается в подпись."""
    user = json.dumps({"id": user_id, "first_name": "Аня"}, ensure_ascii=False)
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAH-test",
        "user": user,
    }
    if start_param is not None:
        fields["start_param"] = start_param
    data_check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    hash_ = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    parts = [f"{k}={urllib.parse.quote(v)}" for k, v in fields.items()]
    parts.append(f"hash={hash_}")
    return "&".join(parts)


# ---------------- чистые юниты (без БД)
def test_verify_returns_start_param_present():
    raw = sign(42, TG_TOKEN, start_param="promo_ab12cd34")
    platform, uid, owner_id, disp, sp = _verify_init_data(raw)
    assert platform == "telegram" and uid == 42
    assert sp == "promo_ab12cd34"


def test_verify_returns_empty_start_param_absent():
    raw = sign(42, TG_TOKEN)
    *_, sp = _verify_init_data(raw)
    assert sp == ""


def test_verify_start_param_tampered_rejected():
    # подпись не покрывает подставленный start_param → отказ
    raw = sign(42, TG_TOKEN, start_param="promo_live")
    tampered = raw.replace("start_param=promo_live", "start_param=promo_evil")
    with pytest.raises(MiniAppAuthError):
        _verify_init_data(tampered)


def test_authed_carries_start_param():
    a = Authed(account=object(), role="buyer", platform="telegram",
               user_id=1, display_name="", start_param="promo_x")
    assert a.start_param == "promo_x"
    b = Authed(account=object(), role="buyer", platform="telegram", user_id=1, display_name="")
    assert b.start_param == ""


# ---------------- хендлер checkout прокидывает source (без PG)
class FakeDatabase:
    def session(self):
        @asynccontextmanager
        async def _cm():
            yield SimpleNamespace()
        return _cm()


class FakeDispatcher:
    def submit_notify(self, platform, fn):
        return True


async def _run_checkout(monkeypatch, start_param: str, *, resolve_live: bool):
    captured: dict = {}

    authed = Authed(account=SimpleNamespace(id=1, platform="telegram"),
                    role="buyer", platform="telegram", user_id=42,
                    display_name="", start_param=start_param)

    async def _auth(request):
        return authed
    monkeypatch.setattr(H, "_authenticate", _auth)

    async def _notify(*args, **kwargs):
        return True
    monkeypatch.setattr(H, "notify_owner", _notify)

    # services.promo.resolve_promo_source_from_db → промо-код или None
    from shop.services import promo as promo_svc

    async def _resolve(session, sp):
        return sp if (resolve_live and promo_svc.is_promo_code(sp)) else None
    monkeypatch.setattr(promo_svc, "resolve_promo_source_from_db", _resolve)

    # services.orders.checkout → перехватываем source
    from shop.services import orders as orders_svc

    async def _checkout(session, *, account, delivery, consent_contact,
                        attempt_id, platform, source):
        captured["source"] = source
        return SimpleNamespace(
            number="#2026-000001", total=Decimal("100.00"),
            items=[1],
        )
    monkeypatch.setattr(orders_svc, "checkout", _checkout)

    app = web.Application(middlewares=[H.api_middleware_errorhandler_factory()])
    app[DISPATCHER_KEY] = FakeDispatcher()
    app[H.DB_KEY] = FakeDatabase()
    H.setup_api_routes(app)
    async with TestClient(TestServer(app)) as c:
        r = await c.post("/api/orders/checkout", json={
            "delivery": {"name": "Аня", "phone": "+7", "address": "x", "comment": ""},
            "consent_contact": True, "attempt_id": "att-1",
        }, headers={"X-Init-Data": sign(42, TG_TOKEN, start_param=start_param or None)})
    assert r.status == 200, await r.text()
    return captured.get("source")


async def test_checkout_source_from_active_promo(monkeypatch):
    assert await _run_checkout(monkeypatch, "promo_ab12cd34", resolve_live=True) == "promo_ab12cd34"


async def test_checkout_source_default_without_promo(monkeypatch):
    # deep-link не промо (например shop) → обычный источник miniapp
    assert await _run_checkout(monkeypatch, "shop", resolve_live=True) == "miniapp"


async def test_checkout_source_default_when_promo_dead(monkeypatch):
    # формат промо, но НЕ активно (resolve вернул None) → miniapp
    assert await _run_checkout(monkeypatch, "promo_ab12cd34", resolve_live=False) == "miniapp"


async def test_checkout_source_default_no_start_param(monkeypatch):
    assert await _run_checkout(monkeypatch, "", resolve_live=True) == "miniapp"
