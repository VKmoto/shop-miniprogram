"""Статус-машина заказов — ЕДИНСТВЕННОЕ место, где переходы разрешены.

Правила (см. SPEC.md §3):

    new → approved → assembling → shipped → completed
      ↘ (любой незавершённый) → cancelled

Принципы, перенятые у референса (handlers/publishing.py):
- переход описывается парой (откуда, куда) и проверяется до записи в БД;
- переход идемпотентен: повторный запрос того же перехода не ошибка, а no-op;
- любое изменение статуса пишется в историю (order_status_history) — «кто и
  когда перевёл» должно читаться без раскопок.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class OrderStatus(str, Enum):
    NEW = "new"
    APPROVED = "approved"
    ASSEMBLING = "assembling"
    SHIPPED = "shipped"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# Человекочитаемые лейблы для UI (SPEC §13: лейблы согласованы).
STATUS_LABELS: dict[OrderStatus, str] = {
    OrderStatus.NEW: "Новый",
    OrderStatus.APPROVED: "Одобрен",
    OrderStatus.ASSEMBLING: "Собирается",
    OrderStatus.SHIPPED: "Отправлен",
    OrderStatus.COMPLETED: "Выполнен",
    OrderStatus.CANCELLED: "Отменён",
}

# Разрешённые переходы. Выход в cancelled — из любого «живого» статуса.
TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.NEW: frozenset({OrderStatus.APPROVED, OrderStatus.CANCELLED}),
    OrderStatus.APPROVED: frozenset({OrderStatus.ASSEMBLING, OrderStatus.CANCELLED}),
    OrderStatus.ASSEMBLING: frozenset({OrderStatus.SHIPPED, OrderStatus.CANCELLED}),
    OrderStatus.SHIPPED: frozenset({OrderStatus.COMPLETED, OrderStatus.CANCELLED}),
    OrderStatus.COMPLETED: frozenset(),   # финал
    OrderStatus.CANCELLED: frozenset(),   # финал
}

# Статусы, в которых заказ ещё «живёт» (нужно для напоминаний и автоочистки).
ACTIVE_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.NEW, OrderStatus.APPROVED, OrderStatus.ASSEMBLING, OrderStatus.SHIPPED}
)
# Заказы в этих статусах не должны напоминать о себе «не собирается N дней».
REMINDER_STATUSES: frozenset[OrderStatus] = frozenset({OrderStatus.APPROVED})


class IllegalTransition(Exception):
    """Запрошен переход, которого нет в таблице."""


@dataclass(frozen=True)
class TransitionResult:
    """Результат попытки перехода: changed=False — идемпотентный no-op."""
    changed: bool
    from_status: OrderStatus
    to_status: OrderStatus


def can_transition(src: OrderStatus, dst: OrderStatus) -> bool:
    return dst in TRANSITIONS[src]


def apply_transition(src: OrderStatus, dst: OrderStatus) -> TransitionResult:
    """Проверить и «совершить» переход.

    Повторный переход в тот же статус — успешный no-op (идемпотентность:
    двойное нажатие кнопки «Одобрить» не должно ломать заказ).
    Переход из финального статуса в любой другой — IllegalTransition.
    """
    if src == dst:
        return TransitionResult(changed=False, from_status=src, to_status=dst)
    if not can_transition(src, dst):
        raise IllegalTransition(
            f"переход «{STATUS_LABELS[src]}» → «{STATUS_LABELS[dst]}» запрещён"
        )
    return TransitionResult(changed=True, from_status=src, to_status=dst)
