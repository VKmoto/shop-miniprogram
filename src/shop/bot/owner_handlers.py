"""Действия владелицы по callback-кнопкам: «Одобрить»/«Отклонить» и смена статуса.

Только владелица (upd.is_owner) может менять статусы — иначе answer_callback «не
вам» и выход. Переходы идут ЧЕРЕЗ сервис shop.services.orders.change_status,
который принимает ORM-объект Order (а не номер) и сверяется со статус-машиной.

Контракт payload (см. notify.build_owner_order_buttons):
    {"a": "appr" | "rej" | "st", "n": "<номер без #>", "s": "<status>"}   # s — для "st"

`database` приходит в хендлер как keyword-аргумент, который registration.py
подвязывает через functools.partial — для Dispatcher хендлер всё равно выглядит
как `async def handler(api, upd)`.

Ошибки статуса-машины (IllegalTransition) и бизнес-ошибки (OrderError) НЕ валят
хендлер — отвечаем русским уведомлением.
"""
from __future__ import annotations

from typing import Optional

from shop.bot.notify import (
    ACTION_APPROVE,
    ACTION_REJECT,
    _full_number,
    order_snapshot_from_order,
)
from shop.domain.orders import STATUS_LABELS, IllegalTransition, OrderStatus

# Уведомления-тосты по действиям (короткие, по-русски).
_NOTIF = {
    ACTION_APPROVE: "Заказ одобрен",
    ACTION_REJECT: "Заказ отменён",
}


def _target_status(action: str, data: dict) -> Optional[str]:
    """Куда переводим по action. None — действие неизвестно/статус невалиден."""
    if action == ACTION_APPROVE:
        return OrderStatus.APPROVED.value
    if action == ACTION_REJECT:
        return OrderStatus.CANCELLED.value
    if action == "st":
        s = str(data.get("s") or "")
        try:
            return OrderStatus(s).value
        except ValueError:
            return None
    return None


def _status_text(number: str, status: str) -> str:
    try:
        label = STATUS_LABELS[OrderStatus(status)]
    except ValueError:
        label = status
    return f"Заказ {number} · статус: {label}"


async def handle_owner_callback(api, upd, *, database) -> None:
    """Обработчик callback-кнопок владелицы. registration.py подвязывает database."""
    callback_id = upd.callback_id
    data = upd.data or {}
    action = str(data.get("a") or "")

    # Защита: чужая рука не должна двигать статусы.
    if not upd.is_owner:
        await api.answer_callback(
            callback_id, notification="Это действие доступно только продавцу"
        )
        return

    target = _target_status(action, data)
    if target is None:
        await api.answer_callback(callback_id, notification="Неизвестное действие")
        return

    number = _full_number(str(data.get("n") or ""))

    from shop.services import orders as orders_svc

    try:
        async with database.session() as session:
            order = await orders_svc.get_order(session, number)
            if order is None:
                await api.answer_callback(callback_id, notification="Заказ не найден")
                return
            # order загружен в ЭТОЙ сессии — change_status принимает ORM-объект.
            await orders_svc.change_status(session, order, target, actor="owner")
            snapshot = order_snapshot_from_order(order)
    except IllegalTransition as exc:
        await api.answer_callback(callback_id, notification=f"Нельзя: {exc}")
        return
    except orders_svc.OrderError as exc:
        await api.answer_callback(callback_id, notification=f"Ошибка: {exc}")
        return

    # Успех: тост + обновить текст сообщения (кнопки-действия убираем — заказ двинут).
    notification = _NOTIF.get(action) or f"Статус: {snapshot['status_label']}"
    await api.answer_callback(callback_id, notification=notification)

    new_text = _status_text(snapshot.get("number", number), snapshot["status"])
    if upd.chat_id and upd.message_id:
        await api.edit_text(upd.chat_id, upd.message_id, new_text)
