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
from shop.tenant_runtime import (
    max_owner_id,
    telegram_owner_id,
    tenant_cache_key,
    webhook_url as active_webhook_url,
)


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
    from shop.services.delivery import service_line
    service = service_line(delivery)
    if service:
        lines.append(t("notify.service", service=service))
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


# ------------------------------------------------------------------ кнопка «Открыть чат»
# Пуш-уведомления несут ОДНУ web_app-кнопку, открывающую мини-апп на чате заказа
# (решение владелицы + правило AGENTS.md «минимум бота, максимум мини-аппа»).
# Deep-link: startapp=chat-<номер без #> → мини-апп читает initDataUnsafe.start_param.
_ME_CACHE: dict[str, tuple[str, str]] = {}


async def _get_me_cached(api) -> tuple[str, str]:
    """(id, username) бота платформы с ленивым кэшем (get_me — сетевой вызов).

    Пустой ответ НЕ кэшируем: разовый сбой сети иначе навсегда оставил бы бота
    «без username», и все MAX-пуши с кнопкой open_app падали бы с
    «Field 'webApp' cannot be null» (реальный прод-инцидент).
    """
    platform = getattr(api, "platform", "") or ""
    cache_key = tenant_cache_key(platform)
    cached = _ME_CACHE.get(cache_key)
    if cached is not None:
        return cached
    me = await api.get_me()
    pair = (str(me[0]), str(me[1]))
    if pair[1]:   # кэшируем только осмысленный ответ (username получен)
        _ME_CACHE[cache_key] = pair
    return pair


async def build_open_chat_button(
    platform: str, order_number: str, *, api: Any = None
) -> ButtonSpec:
    """web_app-кнопка «💬 Открыть чат» → мини-апп на чате нужного заказа.

    Различие платформ (SPEC §6.6):
    - Telegram: url = WEBHOOK_URL/app?startapp=chat-<номер> (адаптер берёт b.url как есть).
    - MAX: open_app deep link https://max.ru/<username>?startapp=chat-<номер> + bot
      в payload. username берём из get_me (кэш) — поэтому для MAX нужен `api`.
    Для Telegram `api` не нужен (url строится из WEBHOOK_URL).
    """
    sp = f"chat-{_bare(order_number or '')}"
    base = active_webhook_url()
    if platform == "max":
        uname = ""
        if api is not None:
            _, uname = await _get_me_cached(api)
            uname = (uname or "").lstrip("@")
        payload: dict[str, Any] = {}
        if uname:
            payload["bot"] = uname
            return ButtonSpec(
                kind="web_app", text=t("notify.open_chat_button"),
                url=f"https://max.ru/{uname}?startapp={sp}", payload=payload,
            )
        # username неизвестен (get_me не ответил) — open_app без bot/link MAX
        # отвергает целиком, поэтому отдаём обычную ссылку на мини-апп.
        url = f"{base}/app?startapp={sp}" if base else ""
        return ButtonSpec(kind="link", text=t("notify.open_chat_button"), url=url)
    url = f"{base}/app?startapp={sp}" if base else ""
    return ButtonSpec(kind="web_app", text=t("notify.open_chat_button"), url=url)


async def build_open_chat_rows(
    platform: str, order_number: str, *, api: Any = None
) -> list[list[ButtonSpec]]:
    """Один ряд с единственной кнопкой «Открыть чат» (валидирован лимитами MAX)."""
    btn = await build_open_chat_button(platform, order_number, api=api)
    rows = [[btn]]
    from shop.messengers.base import validate_rows
    validate_rows(rows)
    return rows


# ------------------------------------------------------------------ чат владелицы
def owner_chat_id(platform: str) -> str:
    """Чат, куда шлём уведомление. TG — id владельца как chat_id;
    MAX — личный диалог «u:<id>» (см. max._route)."""
    if platform == "max":
        return f"u:{max_owner_id()}"
    return str(telegram_owner_id())


def buyer_chat_id(platform: str, external_id: str) -> str:
    """Chat_id покупателя для одностороннего пуша. TG — его user id; MAX — «u:<id>»."""
    if platform == "max":
        return f"u:{external_id}"
    return str(external_id)


# ------------------------------------------------------------------ отправщик
Sender = Callable[[list[list[ButtonSpec]], str], Awaitable[None]]


async def send_notification(
    dispatcher: Any,
    *,
    platform: str,
    chat_id: str,
    text: str,
    order_number: str,
    sender: Optional[Sender] = None,
) -> bool:
    """Односторонний пуш с кнопкой «Открыть чат». Текст готов, кнопку строим под платформу.

    Отправка по приоритету (см. модуль-док): 1) явный `sender` (тесты);
    2) `dispatcher.submit_notify(platform, fn)` — fn(api) в loop воркера;
    3) graceful fallback — временный адаптер в текущем loop.

    Кнопку для MAX строим ВНУТРИ fn(api)/адаптера, т.к. ей нужен get_me (сетевой
    вызов) в loop воркера; для Telegram — сразу (url из WEBHOOK_URL, api не нужен).
    """
    def _norm(p: str) -> str:
        return p if p in ("telegram", "max") else "telegram"

    plat = _norm(platform)

    # 1) Внедряемый отправщик (unit-тесты): кнопка строится без api (Telegram-путь).
    if sender is not None:
        buttons = await build_open_chat_rows(plat, order_number, api=None)
        await sender(buttons, text)
        return True

    # 2) Основной путь прода — loop воркера платформы.
    submit = getattr(dispatcher, "submit_notify", None)
    if callable(submit):
        def _fn(api):
            async def _send():
                buttons = await build_open_chat_rows(plat, order_number, api=api)
                return await api.send_text(chat_id, text, buttons)
            return _send()
        return bool(submit(plat, _fn))

    # 3) Graceful fallback: временный адаптер в ТЕКУЩЕМ loop (для тестов/прямого вызова).
    if plat == "max":
        from shop.messengers.max import MaxAdapter
        adapter = MaxAdapter()
    else:
        from shop.messengers.telegram import TelegramAdapter
        adapter = TelegramAdapter()
    try:
        buttons = await build_open_chat_rows(plat, order_number, api=adapter)
        await adapter.send_text(chat_id, text, buttons)
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            await close()
    return True


async def notify_owner(
    dispatcher: Any,
    database: Any,
    *,
    platform: str,
    order_number: str,
    sender: Optional[Sender] = None,
) -> bool:
    """Загрузить заказ, собрать уведомление «🆕 Новый заказ» и отправить владелице.

    Возвращает True, если заказ найден и отправка выполнена (или поставлена в
    очередь воркера); False — если заказ не найден.
    """
    # 1) Загрузка + текст — синхронно внутри своей сессии (NullPool безопасен).
    async with database.session() as session:
        from shop.services import orders as orders_svc
        order = await orders_svc.get_order(session, _full_number(order_number))
        if order is None:
            return False
        snapshot = order_snapshot_from_order(order)

    text = build_owner_order_text(snapshot)
    return await send_notification(
        dispatcher, platform=platform, chat_id=owner_chat_id(platform),
        text=text, order_number=snapshot.get("number", order_number), sender=sender,
    )


async def notify_chat_reply(
    dispatcher: Any,
    *,
    platform: str,
    chat_id: str,
    order_number: str,
    to_owner: bool,
    sender: Optional[Sender] = None,
) -> bool:
    """Пуш «💬 Ответили в чате» (владелице) / «💬 Продавец ответил» (покупателю).

    Текст короткий, без содержимого сообщения (приватность + правило минимума бота);
    вся переписка — в мини-аппе, куда ведёт кнопка «Открыть чат».
    """
    key = "notify.replied_owner" if to_owner else "notify.replied_buyer"
    text = t(key, number=order_number)
    return await send_notification(
        dispatcher, platform=platform, chat_id=chat_id,
        text=text, order_number=order_number, sender=sender,
    )
