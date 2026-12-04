"""Вебхук-приёмники: секрет, ответ 200 мгновенно, backpressure."""
from aiohttp.test_utils import TestClient, TestServer

from shop.api.dispatcher import Dispatcher
from shop.main import create_app

SECRET = "test-webhook-secret"


def _app_with(dispatcher):
    return create_app(dispatcher=dispatcher)


async def _client(app):
    return TestClient(TestServer(app))


async def test_webhook_rejects_missing_secret():
    async with await _client(_app_with(Dispatcher())) as client:
        r = await client.post("/webhooks/max", json={"event_type": "message_created"})
        assert r.status == 403
        r = await client.post("/webhooks/telegram", json={"message": {}})
        assert r.status == 403


async def test_webhook_rejects_wrong_secret():
    async with await _client(_app_with(Dispatcher())) as client:
        r = await client.post("/webhooks/max", json={},
                              headers={"X-Max-Bot-Api-Secret": "wrong"})
        assert r.status == 403
        r = await client.post("/webhooks/telegram", json={},
                              headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
        assert r.status == 403


async def test_webhook_accepts_correct_secret_instantly():
    d = Dispatcher()
    async with await _client(_app_with(d)) as client:
        r = await client.post(
            "/webhooks/max",
            json={"event_type": "message_created",
                  "message": {"chat_id": 1, "body": {"mid": "m", "text": "hi"},
                              "sender": {"user": {"user_id": 2}}}},
            headers={"X-Max-Bot-Api-Secret": SECRET})
        assert r.status == 200
        r = await client.post(
            "/webhooks/telegram",
            json={"message": {"message_id": 1, "chat": {"id": 2},
                              "from": {"id": 3}, "text": "hi"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
        assert r.status == 200


async def test_webhook_bad_json_still_200():
    """Мусорное тело не должно провоцировать ретраи мессенджера."""
    async with await _client(_app_with(Dispatcher())) as client:
        r = await client.post("/webhooks/max", data="<html>",
                              headers={"X-Max-Bot-Api-Secret": SECRET})
        assert r.status == 200


async def test_webhook_unknown_event_200_and_not_queued():
    d = Dispatcher()
    async with await _client(_app_with(d)) as client:
        r = await client.post("/webhooks/max", json={"event_type": "chat_title_changed"},
                              headers={"X-Max-Bot-Api-Secret": SECRET})
        assert r.status == 200
        assert d._workers["max"].pending == 0     # не наше событие — не в очереди


async def test_webhook_backpressure_503():
    d = Dispatcher()
    # забиваем очередь MAX вручную: worker-потоки не запущены, pending не спадает
    payload = {"event_type": "message_created",
               "message": {"chat_id": 5, "body": {"mid": "m", "text": "x"},
                           "sender": {"user": {"user_id": 6}}}}
    for _ in range(64):
        assert d.submit_max(payload)
    async with await _client(_app_with(d)) as client:
        r = await client.post("/webhooks/max", json=payload,
                              headers={"X-Max-Bot-Api-Secret": SECRET})
        assert r.status == 503
