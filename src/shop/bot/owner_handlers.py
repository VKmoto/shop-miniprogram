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
    _full_number,
    order_snapshot_from_order,
)
from shop.domain.orders import IllegalTransition, OrderStatus
from shop.kit.i18n import status_label, t

# Wire-контракт payload'а callback-кнопок владелицы. Строки — идентификаторы, не
# переводимые тексты. «Одобрить»/«Отклонить» (appr/rej) приходят из старых сообщений;
# в новых пушах владелице их уже нет (правило «минимум бота») — приёмка идёт в мини-аппе.
# Кнопки напоминаний из фоновых job'ов (создаёт jobs.reminder) — job_del / job_msg.
ACTION_APPROVE = "appr"
ACTION_REJECT = "rej"
ACTION_JOB_DEL = "job_del"
ACTION_JOB_MSG = "job_msg"


def _target_status(action: str, data: dict) -> Optional[str]:
    """Куда переводим по action. None — действие неизвестно/статус невалиден."""
    if action == ACTION_APPROVE:
        return OrderStatus.APPROVED.value
    if action == ACTION_REJECT or action == ACTION_JOB_DEL:
        # «Отклонить» и «Удалить» (из напоминания) — оба отменяют заказ.
        return OrderStatus.CANCELLED.value
    if action == "st":
        s = str(data.get("s") or "")
        try:
            return OrderStatus(s).value
        except ValueError:
            return None
    return None


def _status_text(number: str, status: str) -> str:
    return t("owner.status_line", number=number, label=status_label(status))


async def _show_buyer_contact(api, upd, database, number: str) -> None:
    """«Написать покупателю» из напоминания: показать владелице контакты покупателя.

    Контакты (телефон из доставки, username покупателя) шлём ТОЛЬКО владелице
    (проверка is_owner уже пройдена выше). Текст — ответом на callback + правкой
    текста сообщения, чтобы владелица видела контакты прямо под напоминанием.
    """
    from shop.db.models import PlatformAccount
    from shop.services import orders as orders_svc

    async with database.session() as session:
        order = await orders_svc.get_order(session, number)
        if order is None:
            await api.answer_callback(upd.callback_id, notification=t("owner.order_not_found"))
            return
        parts = []
        if order.customer_name:
            parts.append(order.customer_name)
        if order.customer_phone:
            parts.append(order.customer_phone)
        delivery = order.delivery or {}
        if delivery.get("address"):
            parts.append(str(delivery["address"]))
        username = None
        if order.account_id:
            acc = await session.get(PlatformAccount, order.account_id)
            if acc and acc.username:
                username = acc.username
        if not parts and not username:
            await api.answer_callback(
                upd.callback_id, notification=t("buyer.contact_not_found"))
            return
        # Профиль-ссылка, если есть username.
        text = (
            t("buyer.contact_title", value=" · ".join(parts))
            if parts else t("buyer.contact_title_bare")
        )
        link = ""
        if username:
            u = username.lstrip("@")
            host = "max.ru" if (order.platform == "max") else "t.me"
            link = f"https://{host}/{u}"
            text += "\n" + t("buyer.profile_line", link=link)

    await api.answer_callback(upd.callback_id, notification=t("buyer.contact_shown"))
    if upd.chat_id and upd.message_id:
        await api.edit_text(upd.chat_id, upd.message_id, text)


async def handle_owner_callback(api, upd, *, database) -> None:
    """Обработчик callback-кнопок владелицы. registration.py подвязывает database."""
    callback_id = upd.callback_id
    data = upd.data or {}
    action = str(data.get("a") or "")

    # Защита: чужая рука не должна двигать статусы.
    if not upd.is_owner:
        await api.answer_callback(
            callback_id, notification=t("owner.only_seller")
        )
        return

    # «Написать покупателю» — не меняет статус, а показывает контакты.
    if action == ACTION_JOB_MSG:
        number = _full_number(str(data.get("n") or ""))
        await _show_buyer_contact(api, upd, database, number)
        return

    target = _target_status(action, data)
    if target is None:
        await api.answer_callback(callback_id, notification=t("owner.unknown_action"))
        return

    number = _full_number(str(data.get("n") or ""))

    from shop.services import orders as orders_svc

    try:
        async with database.session() as session:
            order = await orders_svc.get_order(session, number)
            if order is None:
                await api.answer_callback(callback_id, notification=t("owner.order_not_found"))
                return
            # order загружен в ЭТОЙ сессии — change_status принимает ORM-объект.
            await orders_svc.change_status(session, order, target, actor="owner")
            snapshot = order_snapshot_from_order(order)
    except IllegalTransition as exc:
        await api.answer_callback(callback_id, notification=t("owner.illegal_transition", reason=str(exc)))
        return
    except orders_svc.OrderError as exc:
        await api.answer_callback(callback_id, notification=t("owner.error", reason=str(exc)))
        return

    # Успех: тост + обновить текст сообщения (кнопки-действия убираем — заказ двинут).
    _notif_key = {ACTION_APPROVE: "owner.notif_approved", ACTION_REJECT: "owner.notif_rejected"}
    notification = (
        t(_notif_key[action]) if action in _notif_key
        else t("owner.notif_status", label=snapshot["status_label"])
    )
    await api.answer_callback(callback_id, notification=notification)

    new_text = _status_text(snapshot.get("number", number), snapshot["status"])
    if upd.chat_id and upd.message_id:
        await api.edit_text(upd.chat_id, upd.message_id, new_text)
