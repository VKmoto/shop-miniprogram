"""Сервис чата заказа (продавец↔покупатель внутри мини-аппа).

Здесь только доменно-нейтральные builders/запись: форматирование системной
карточки заказа (первое сообщение чата), сообщений участников и отправки
актуальных реквизитов оплаты. Настоящие сообщения пишутся через chat_repo в
той же сессии, что и вызывающий (API-обработчик / сервис оформления).

Правило владелицы: заказ создаётся СРАЗУ с чатом. Первое сообщение — системная
карточка заказа (is_system=True) от имени покупателя; дальше пишут покупатель
(author=buyer) и владелица (author=owner). Бот лишь пушит «новый заказ / ответили».
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from shop.api.serialize import money
from shop.db import chat_repo
from shop.db.models import Order, OrderMessage, PaymentDetail
from shop.kit.i18n import t


def order_card_snapshot(order: Any) -> dict:
    """Простой snapshot заказа для карточки чата. Вызывать ВНУТРИ активной сессии
    (нужны items). Деньги — строки "0.00" (front не парсит float)."""
    items: list[dict] = []
    for it in getattr(order, "items", []) or []:
        items.append({
            "title": getattr(it, "title_snap", "") or "",
            "price": money(getattr(it, "price_snap", 0)),
            "qty": int(getattr(it, "qty", 0) or 0),
        })
    delivery = getattr(order, "delivery", None) or {}
    if not isinstance(delivery, dict):
        delivery = {}
    return {
        "number": getattr(order, "number", "") or "",
        "customer_name": getattr(order, "customer_name", "") or "",
        "customer_phone": getattr(order, "customer_phone", "") or "",
        "total": money(getattr(order, "total", 0)),
        "items": items,
        "delivery": delivery,
        "comment": getattr(order, "comment", "") or "",
    }


def build_order_card_text(snap: dict) -> str:
    """Текст системной карточки заказа — первое сообщение чата (чисто, без сети)."""
    snap = snap or {}
    lines: list[str] = [t("chat.card_title", number=snap.get("number", "")).strip()]

    buyer = " · ".join(x for x in (snap.get("customer_name", ""), snap.get("customer_phone", "")) if x)
    if buyer:
        lines.append(t("notify.buyer_line", value=buyer))

    items = snap.get("items") or []
    if items:
        lines.append(t("notify.composition"))
        for it in items:
            lines.append(t("notify.item_line", title=it.get("title", "") or "—",
                           qty=int(it.get("qty", 0) or 0), price=it.get("price", "0.00")))

    lines.append(t("notify.total", total=snap.get("total", "0.00")))

    from shop.services.delivery import service_line
    service = service_line(snap.get("delivery"))
    if service:
        lines.append(t("notify.service", service=service))
    address = (snap.get("delivery") or {}).get("address")
    if address:
        lines.append(t("notify.address", address=address))
    comment = snap.get("comment") or (snap.get("delivery") or {}).get("comment") or ""
    if comment:
        lines.append(t("notify.comment", comment=comment))

    return "\n".join(lines)


async def create_order_card(session: AsyncSession, order: Order) -> OrderMessage:
    """Положить в чат системную карточку заказа (первое сообщение). Идемпотентность
    обеспечивает вызывающий (карточка создаётся один раз при оформлении)."""
    text = build_order_card_text(order_card_snapshot(order))
    return await chat_repo.add_message(
        session, order.id, author="buyer", text=text, is_system=True,
    )


async def add_user_message(
    session: AsyncSession, order: Order, *, author: str, text: str, author_id: str = "",
    photo_tg_file_id: Optional[str] = None, photo_max_token: Optional[str] = None,
    photo_platform: Optional[str] = None, photo_mid: Optional[str] = None,
    agent_id: Optional[int] = None, agent_name: Optional[str] = None,
) -> OrderMessage:
    """Сообщение от участника (buyer|owner). Пустой текст без фото не пишем."""
    text = (text or "").strip()
    has_photo = bool(photo_tg_file_id or photo_max_token)
    if not text and not has_photo:
        raise ValueError("пустое сообщение")
    msg = await chat_repo.add_message(
        session, order.id, author=author, text=text[:4000], author_id=author_id,
        photo_tg_file_id=photo_tg_file_id, photo_max_token=photo_max_token,
        photo_platform=photo_platform, photo_mid=photo_mid,
        agent_id=agent_id, agent_name=agent_name,
    )
    if getattr(order, "agent_id", None):
        from shop.services import agent_events

        agent_events.publish(int(order.agent_id), {
            "type": "message.created",
            "number": order.number,
            "message": {
                "id": str(msg.id), "author": author, "text": msg.text[:1000],
                "agent": ({"id": str(agent_id), "name": agent_name or ""} if agent_id else None),
            },
        })
    return msg


async def send_payment_details(
    session: AsyncSession, order: Order, payment: PaymentDetail, *, author_id: str = "",
) -> OrderMessage:
    """Владелица отправляет покупателю актуальные реквизиты как сообщение чата."""
    label = (payment.label or "").strip()
    value = (payment.value or "").strip()
    body = f"{label}\n{value}" if label else value
    text = f"{t('chat.payment_header')}\n{body}".strip()
    return await chat_repo.add_message(
        session, order.id, author="owner", text=text, author_id=author_id, is_system=False,
    )


async def add_tracking_message(
    session: AsyncSession, order: Order, *, tracking: str,
) -> OrderMessage:
    """Служебное сообщение в чат: владелица указала/обновила трек-номер."""
    return await chat_repo.add_message(
        session, order.id, author="system", text=t("chat.tracking_message", tracking=tracking),
        is_system=True,
    )


def message_view(m: OrderMessage) -> dict:
    """JSON-форма сообщения для мини-аппа (front ждёт стабильные поля)."""
    v: dict = {
        "id": str(m.id),
        "author": m.author,
        "text": m.text,
        "is_system": bool(m.is_system),
        "created_at": m.created_at.isoformat() if m.created_at else "",
    }
    # Фото (если есть): отдаём подписанный URL для <img src>, id не перебираем.
    # getattr с дефолтом — чтобы безопасные тестовые объекты без фото-полей не падали.
    # Сообщение написал ассистент — фронт и продавец должны это видеть.
    if getattr(m, "agent_id", None):
        v["agent"] = {
            "id": str(m.agent_id),
            "name": getattr(m, "agent_name", None) or "",
        }
    if getattr(m, "photo_tg_file_id", None) or getattr(m, "photo_max_token", None):
        from shop.kit.signed_url import photo_url
        v["photo_url"] = photo_url(int(m.id), getattr(m, "photo_platform", None) or "telegram")
    return v
