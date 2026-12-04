"""Статус-машина заказов: все легальные и нелегальные переходы (DoD Этапа 1)."""
import pytest

from shop.domain.orders import (
    ACTIVE_STATUSES,
    REMINDER_STATUSES,
    TRANSITIONS,
    IllegalTransition,
    OrderStatus,
    apply_transition,
    can_transition,
)

S = OrderStatus


def _is_final(status: OrderStatus) -> bool:
    return TRANSITIONS[status] == frozenset()


def test_happy_path_full_lifecycle():
    chain = [S.NEW, S.APPROVED, S.ASSEMBLING, S.SHIPPED, S.COMPLETED]
    for src, dst in zip(chain, chain[1:]):
        res = apply_transition(src, dst)
        assert res.changed and res.from_status == src and res.to_status == dst


@pytest.mark.parametrize("src", list(S))
def test_repeat_transition_is_idempotent_noop(src):
    res = apply_transition(src, src)
    assert not res.changed and res.from_status == src and res.to_status == src


@pytest.mark.parametrize("src", [S.NEW, S.APPROVED, S.ASSEMBLING, S.SHIPPED])
def test_cancel_from_any_live_status(src):
    assert can_transition(src, S.CANCELLED)
    assert apply_transition(src, S.CANCELLED).changed


@pytest.mark.parametrize("final", [S.COMPLETED, S.CANCELLED])
def test_final_statuses_are_dead(final):
    assert _is_final(final)
    for other in S:
        if other is not final:
            assert not can_transition(final, other)
            with pytest.raises(IllegalTransition):
                apply_transition(final, other)


def test_cannot_skip_stages():
    # new сразу в assembling/shipped/completed — нельзя
    for dst in (S.ASSEMBLING, S.SHIPPED, S.COMPLETED):
        assert not can_transition(S.NEW, dst)
    # approved сразу в shipped/completed — нельзя
    for dst in (S.SHIPPED, S.COMPLETED):
        assert not can_transition(S.APPROVED, dst)
    # назад — нельзя никуда
    assert not can_transition(S.SHIPPED, S.APPROVED)
    assert not can_transition(S.ASSEMBLING, S.NEW)


def test_cancelled_cannot_revive():
    assert not can_transition(S.CANCELLED, S.APPROVED)


def test_reminder_statuses_new_and_approved():
    # напоминание «не ответили в чате» — по новым и одобренным, но ещё не взятым
    # в сборку (решение владелицы: одобрение не блокирует общение).
    assert REMINDER_STATUSES == frozenset({S.NEW, S.APPROVED})


def test_reminder_statuses_exclude_final_and_in_progress():
    # исполненные и отменённые напоминаний НЕ получают; взятые в сборку/доставку — тоже.
    assert S.COMPLETED not in REMINDER_STATUSES
    assert S.CANCELLED not in REMINDER_STATUSES
    assert S.ASSEMBLING not in REMINDER_STATUSES
    assert S.SHIPPED not in REMINDER_STATUSES


def test_active_statuses_exclude_final():
    assert S.COMPLETED not in ACTIVE_STATUSES
    assert S.CANCELLED not in ACTIVE_STATUSES
    assert {S.NEW, S.APPROVED, S.ASSEMBLING, S.SHIPPED} == ACTIVE_STATUSES


def test_every_status_declares_transitions():
    assert set(TRANSITIONS) == set(S)
