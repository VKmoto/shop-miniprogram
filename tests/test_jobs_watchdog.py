"""Unit-тесты watchdog: get_me=None/exception → зовётся register_webhook.

Сеть не трогаем — адаптеры фейковые, инъектируются прямо в check_webhooks.
"""
from __future__ import annotations

from shop.jobs.watchdog import check_webhooks, enabled_platforms, webhook_url_for


def test_webhook_url_for_appends_platform_route():
    """Сторож обязан ставить вебхув на маршрут приложения, а не на корень домена."""
    assert webhook_url_for("https://shop.amvera.ru", "telegram") == \
        "https://shop.amvera.ru/webhooks/telegram"
    assert webhook_url_for("https://shop.amvera.ru/", "max") == \
        "https://shop.amvera.ru/webhooks/max"
    # неизвестной платформе суффикс не придумываем — только база
    assert webhook_url_for("https://shop.amvera.ru/", "unknown") == "https://shop.amvera.ru"


class FakeAdapter:
    def __init__(self, platform, me_result=None, get_me_raises=False):
        self.platform = platform
        self._me = me_result
        self._raise = get_me_raises
        self.get_me_calls = 0
        self.register_calls: list[tuple] = []
        self.closed = False

    async def get_me(self):
        self.get_me_calls += 1
        if self._raise:
            raise RuntimeError("сеть легла")
        return self._me  # может быть ("", "") / None / ("123","bot")

    async def register_webhook(self, url, secret):
        self.register_calls.append((url, secret))
        return True

    async def close(self):
        self.closed = True


async def test_watchdog_registers_when_get_me_empty():
    """get_me вернул пустой id → вебхув переустанавливаем (реконнект)."""
    ad = FakeAdapter("telegram", me_result=("", ""))
    ok = await check_webhooks({"telegram": ad}, url="https://x.amvera.ru", secret="s3cr3t")
    assert ok is False
    # сторож достраивает платформенный маршрут, а не ставит голый домен
    assert ad.register_calls == [("https://x.amvera.ru/webhooks/telegram", "s3cr3t")]
    assert ad.closed is True


async def test_watchdog_reconnects_when_get_me_raises():
    ad = FakeAdapter("max", get_me_raises=True)
    ok = await check_webhooks({"max": ad}, url="https://x.amvera.ru", secret="s")
    assert ok is False
    assert ad.register_calls == [("https://x.amvera.ru/webhooks/max", "s")]
    assert ad.closed is True


async def test_watchdog_healthy_registers_and_returns_true():
    """Бот онлайн → register_webhook всё равно идемпотентно дёргаем; True."""
    ad = FakeAdapter("telegram", me_result=("111", "shopbot"))
    ok = await check_webhooks({"telegram": ad}, url="https://x.amvera.ru", secret="s")
    assert ok is True
    assert len(ad.register_calls) == 1


async def test_watchdog_mixed_returns_false_if_any_bad():
    good = FakeAdapter("telegram", me_result=("1", "a"))
    bad = FakeAdapter("max", me_result=("", ""))
    ok = await check_webhooks({"telegram": good, "max": bad},
                              url="https://x", secret="s")
    assert ok is False
    # обе платформы закрыты
    assert good.closed and bad.closed


def test_enabled_platforms_from_tokens(monkeypatch):
    from shop import config
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    monkeypatch.setattr(config, "MAX_BOT_TOKEN", "", raising=False)
    assert enabled_platforms() == ["telegram"]
    monkeypatch.setattr(config, "MAX_BOT_TOKEN", "mtok", raising=False)
    assert set(enabled_platforms()) == {"telegram", "max"}
