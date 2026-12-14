"""Юнит-тесты агентского доступа (без БД): настройки, токены, лимиты."""
from __future__ import annotations

from shop.services import agents as a


def test_defaults_are_off_and_confirmation_on():
    s = a._to_settings(None)
    assert s.enabled is False
    assert s.buyer_enabled is False
    assert s.owner_enabled is False
    assert s.require_confirmation is True
    assert s.allows("buyer") is False and s.allows("owner") is False


def test_kind_toggles_are_independent():
    s = a._to_settings({"enabled": True, "buyer_enabled": True, "owner_enabled": False})
    assert s.allows("buyer") is True
    assert s.allows("owner") is False

    s = a._to_settings({"enabled": True, "buyer_enabled": False, "owner_enabled": True})
    assert s.allows("buyer") is False
    assert s.allows("owner") is True


def test_global_switch_overrides_kind():
    s = a._to_settings({"enabled": False, "buyer_enabled": True, "owner_enabled": True})
    assert s.allows("buyer") is False
    assert s.allows("owner") is False


def test_token_hashing_and_hint():
    token = a.generate_token()
    assert token.startswith("agt_")
    assert a.hash_token(token) == a.hash_token(token)
    assert a.hash_token(token) != a.hash_token(token + "x")
    hint = a.token_hint(token)
    assert hint.startswith(token[:8])
    assert token not in hint


def test_scopes_by_kind():
    owner = set(a.scopes_for("owner"))
    buyer = set(a.scopes_for("buyer"))
    assert "orders:status" in owner and "orders:status" not in buyer
    assert "orders:write" in buyer
    assert "catalog:read" in owner and "catalog:read" in buyer


def test_rate_limit_counts_per_agent():
    a.reset_rate_limits()
    assert a.check_rate(1, 2) is True
    assert a.check_rate(1, 2) is True
    assert a.check_rate(1, 2) is False       # лимит исчерпан
    assert a.check_rate(2, 1) is True        # другой агент — свой счётчик
    a.reset_rate_limits()


def test_events_bus_pub_sub_for_agent():
    from shop.services import agent_events

    agent_events.reset()
    q = agent_events.subscribe(7)
    agent_events.publish(7, {"type": "order.created", "number": "#1"})
    event = q.get_nowait()
    assert event["type"] == "order.created"
    assert event["number"] == "#1"
    assert event["id"]
    # чужому агенту событие не приходит
    other = agent_events.subscribe(8)
    agent_events.publish(7, {"type": "order.status"})
    assert other.empty()
    agent_events.unsubscribe(7, q)
    agent_events.unsubscribe(8, other)
    agent_events.reset()
