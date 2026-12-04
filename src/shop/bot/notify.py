"""Уведомление владелицы о новом заказе: чистые builders + отправщик.

Разделение, важное для тестов:
- `build_owner_order_text` / `build_owner_order_buttons` / `order_snapshot_from_order`
  — ЧИСТЫЕ функции (без сети, без БД), легко проверяются unit-тестами;
- `notify_owner` — оркестратор: грузит заказ из БД в СВОЕЙ сессии, собирает
  snapshot/text/buttons синхронно, а сетевую отправку делегирует (см. ниже).

Отправка. Адаптер (TelegramAdapter/MaxAdapter) живёт в воркере платформы, а
`notify_owner` вызывают из HTTP-мейн-лупа (после checkout в handlers.checkout).
Прямой send_text из чужого loop недопустим (aiohttp-сессия привязана к loop).
Поэтому отправку выбираем по приоритету:
1) явный `sender(buttons, text)` — внедряемый для тестов и для гибкости;
2) `dispatcher.submit_notify(platform, fn)` — запланированный метод Dispatcher,
   выполняющий `fn(api)` в loop воркера (его добавит владелец, см. отчёт);
3) graceful fallback — временный адаптер платформы (создать → send_text → close).
   Работает ТОЛЬКО когда notify_owner исполняется в том же loop, где будет создан
   адаптер (этого достаточно для unit-тестов и для вызова напрямую из того же loop).

Числа формата «деньги» берём из shop.api.serialize.money — формат «0.00».
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

from shop import config
from shop.api.serialize import money
from shop.kit.i18n import status_label as _status_label, t
from shop.messengers.base import ButtonSpec

# Короткие ключи payload'а, чтобы TG callback_data уложился в 64 байта.
ACTION_APPROVE = "appr"
ACTION_REJECT = "rej"


# ------------------------------------------------------------------ номер заказа
def _bare(number: str) -> str:
    """Номер без ведущего '#' (как храним в компактном payload)."""
    return number[1:] if number.startswith("#") else number


def _full_number(number: str) -> str:
    """Полный номер как в БД — С ведущим '#' (get_order ищет Order.number == '#…')."""
    return number if number.startswith("#") else f"#{number}"


# ------------------------------------------------------------------ snapshot
def order_snapshot_from_order(order: Any) -> dict:
    """Из ORM-объекта Order → простые поля (str/int/dict). Вызывать ВНУТРИ активной
    сессии: после выхода relationship-items могут быть недоступны.

    items → [{title_snap, price_snap:str("0.00"), qty:int}].
    """
    items: list[dict] = []
    for it in getattr(order, "items", []) or []:
        items.append({
            "title_snap": getattr(it, "title_snap", "") or "",
            "price_snap": money(getattr(it, "price_snap", 0)),
            "qty": int(getattr(it, "qty", 0) or 0),
        })
    status = getattr(order, "status", "") or ""
    label = _status_label(status)
    delivery = getattr(order, "delivery", None) or {}
    if not isinstance(delivery, dict):
        delivery = {}
    return {
        "number": getattr(order, "number", "") or "",
        "status": status,
        "status_label": label,
        "customer_name": getattr(order, "customer_name", "") or "",
        "customer_phone": getattr(order, "customer_phone", "") or "",
        "total": money(getattr(order, "total", 0)),
        "items": items,
        "delivery": delivery,
        "comment": getattr(order, "comment", "") or "",
        "source": getattr(order, "source", "") or "",
        "platform": getattr(order, "platform", "") or "",
    }


# ------------------------------------------------------------------ текст
def build_owner_order_text(order_snapshot: dict) -> str:
    """Русский текст уведомления владелице: номер, покупатель, состав, итог,
    доставка, источник. Деньги уже строками «0.00» из snapshot."""
    snap = order_snapshot or {}
    number = snap.get("number", "") or ""
    name = snap.get("customer_name", "") or ""
    phone = snap.get("customer_phone", "") or ""

    lines: list[str] = [t("notify.new_order", number=number).strip()]

    buyer = " · ".join(x for x in (name, phone) if x)
    if buyer:
        lines.append(t("notify.buyer_line", value=buyer))

    items = snap.get("items") or []
    if items:
        lines.append(t("notify.composition"))
        for it in items:
            title = it.get("title_snap", "") or "—"
            qty = int(it.get("qty", 0) or 0)
            price = it.get("price_snap", "0.00")
            lines.append(t("notify.item_line", title=title, qty=qty, price=price))

    lines.append(t("notify.total", total=snap.get("total", "0.00")))

    delivery = snap.get("delivery") or {}
    address = delivery.get("address") if isinstance(delivery, dict) else None
    if address:
        lines.append(t("notify.address", address=address))
    dcomment = delivery.get("comment") if isinstance(delivery, dict) else None
    comment = snap.get("comment") or dcomment or ""
    if comment:
        lines.append(t("notify.comment", comment=comment))

    source = snap.get("source")
    if source:
        lines.append(t("notify.source", source=source))

    return "\n".join(lines)


# ------------------------------------------------------------------ кнопки
def build_owner_order_buttons(order_number: str) -> list[list[ButtonSpec]]:
    """Один ряд: «Одобрить» (a=appr) и «Отклонить» (a=rej).

    payload компактный: {"a":"appr","n":"<номер без #>"} — ключи короткие, чтобы
    TG callback_data гарантированно уложился в 64 байта (проверяется ButtonSpec).
    """
    n = _bare(order_number or "")
    return [[
        ButtonSpec(kind="callback", text=t("owner.approve_button"), payload={"a": ACTION_APPROVE, "n": n}),
        ButtonSpec(kind="callback", text=t("owner.reject_button"), payload={"a": ACTION_REJECT, "n": n}),
    ]]


# ------------------------------------------------------------------ чат владелицы
def owner_chat_id(platform: str) -> str:
    """Чат, куда шлём уведомление. TG — id владельца как chat_id;
    MAX — личный диалог «u:<id>» (см. max._route)."""
    if platform == "max":
        return f"u:{config.MAX_OWNER_ID}"
    return str(config.TELEGRAM_OWNER_ID)


# ------------------------------------------------------------------ отправщик
Sender = Callable[[list[list[ButtonSpec]], str], Awaitable[None]]


async def notify_owner(
    dispatcher: Any,
    database: Any,
    *,
    platform: str,
    order_number: str,
    sender: Optional[Sender] = None,
) -> bool:
    """Загрузить заказ, собрать уведомление и отправить владелице.

    Возвращает True, если заказ найден и отправка выполнена (или поставлена в
    очередь воркера); False — если заказ не найден.
    """
    # 1) Загрузка + builders — синхронно внутри своей сессии (NullPool безопасен).
    async with database.session() as session:
        from shop.services import orders as orders_svc
        order = await orders_svc.get_order(session, _full_number(order_number))
        if order is None:
            return False
        snapshot = order_snapshot_from_order(order)

    text = build_owner_order_text(snapshot)
    buttons = build_owner_order_buttons(snapshot.get("number", order_number))
    chat_id = owner_chat_id(platform)

    # 2) Отправка — по приоритету.
    if sender is not None:
        await sender(buttons, text)
        return True

    submit = getattr(dispatcher, "submit_notify", None)
    if callable(submit):
        # fn(api) будет выполнен в loop воркера (run_until_complete на него).
        def _fn(api):
            return api.send_text(chat_id, text, buttons)
        return bool(submit(platform, _fn))

    # 3) Graceful fallback: временный адаптер в ТЕКУЩЕМ loop (для тестов/прямого вызова).
    if platform == "max":
        from shop.messengers.max import MaxAdapter
        adapter = MaxAdapter()
    else:
        from shop.messengers.telegram import TelegramAdapter
        adapter = TelegramAdapter()
    try:
        await adapter.send_text(chat_id, text, buttons)
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            await close()
    return True
