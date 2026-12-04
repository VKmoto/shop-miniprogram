"""Каркас: конфиг, приложение, перенесённые модули должны импортироваться."""
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


def test_config_loaded():
    from shop import config

    assert config.DATABASE_URL.startswith("postgresql://")
    assert config.N_DAYS_REMINDER >= 1
    assert config.RETENTION_DAYS >= 1


async def test_health_endpoint():
    from shop.main import create_app

    app = create_app()
    assert isinstance(app, web.Application)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/")
        assert resp.status == 200
        assert (await resp.text()) == "ok"


def test_kit_modules_import():
    # перенесённый каркас: worker/miniapp/валидация initData/FSM/tls
    from shop.kit import fsm, miniapp, money, redis_guard, search_parser  # noqa: F401
    from shop.kit import timefmt, tls, validation, webhook_secret, worker  # noqa: F401


def test_minidata_validation_roundtrip():
    """Подпись initData (алгоритм общий для TG и MAX) проходит и ломается на порче."""
    import hashlib
    import hmac
    from urllib.parse import quote

    from shop.kit.miniapp import validate_init_data

    token = "42:TESTTOKEN"
    user = '{"id":7,"first_name":"Petya","last_name":"","username":"p","language_code":"ru","photo_url":null}'
    params = {
        "auth_date": "1771409719",
        "query_id": "abc",
        "user": user,
    }
    data_check = "\n".join(f"{k}={params[k]}" for k in sorted(params))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    hash_hex = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    init_data = "&".join(f"{k}={quote(params[k], safe='')}" for k in params) + f"&hash={hash_hex}"

    # now=auth_date+60: подпись проверяем при «свежести», возраст ≤ 1 ч
    result = validate_init_data(init_data, token, now=1771409719 + 60)
    assert result["user_id"] == 7

    # портим подпись — должна быть ошибка
    bad = init_data.replace(hash_hex, "0" * 64)
    try:
        validate_init_data(bad, token, now=1771409719 + 60)
        assert False, "ожидалось исключение"
    except Exception:
        pass
