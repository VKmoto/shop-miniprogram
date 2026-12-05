"""Сериализация ORM-объектов в ровно те JSON-формы, что ждёт мини-апп (types.ts).

Единая точка, чтобы фронт и бэк не разъезжались: деньги — строка "0.00", даты —
ISO8601 UTC, id — строки (JS-safe). Если поле не пришло из relationship — отдаём
безопасный дефолт, а не 500.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from shop.db.models import Order, OrderItem, Product, ProductMedia
from shop.kit.i18n import status_label


def _s(value: Any) -> str:
    return "" if value is None else str(value)


def money(value: Any) -> str:
    """Numeric -> строка "450.00" (фронт никогда не парсит float для арифметики)."""
    if value is None:
        return "0.00"
    return str(Decimal(str(value)).quantize(Decimal("0.01")))


def iso(dt: Optional[datetime]) -> str:
    return dt.isoformat() if dt else ""


def _label(status: str) -> str:
    return status_label(status)


def media_ref(m: ProductMedia) -> dict:
    return {"id": str(m.id), "kind": m.kind, "thumbnail_url": f"/media/{m.id}"}


def media_full(m: ProductMedia) -> dict:
    return {"id": str(m.id), "kind": m.kind, "url": f"/media/{m.id}"}


def category_tree(categories, counts: dict[int, int] | None = None) -> list[dict]:
    """Плоский список категорий -> дерево по parent_id (фронт ждёт children).

    counts — сколько товаров висит непосредственно на разделе (для админки:
    показать «N товаров» и предупредить при удалении непустого раздела).
    """
    by_id: dict[int, dict] = {}
    for c in categories:
        by_id[c.id] = {
            "id": str(c.id), "name": c.name, "emoji": _s(c.emoji),
            "parent_id": None if c.parent_id is None else str(c.parent_id),
            "product_count": int((counts or {}).get(c.id, 0)),
            "children": [],
        }
    roots: list[dict] = []
    for c in categories:
        node = by_id[c.id]
        if c.parent_id is not None and c.parent_id in by_id:
            by_id[c.parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


def catalog_product(p: Product) -> dict:
    return {
        "id": str(p.id), "title": p.title, "price": money(p.price),
        "category_id": "" if p.category_id is None else str(p.category_id),
        "media": [media_ref(m) for m in getattr(p, "media", []) if not m.is_broken],
    }


def product_full(p: Product) -> dict:
    return {
        "id": str(p.id), "title": p.title, "description": _s(p.description),
        "price": money(p.price), "stock": p.stock,
        "category_id": "" if p.category_id is None else str(p.category_id),
        "media": [media_full(m) for m in getattr(p, "media", []) if not m.is_broken],
    }


def owner_product(p: Product) -> dict:
    d = product_full(p)
    d["is_active"] = bool(p.is_active)
    d["position"] = int(p.position or 0)
    return d


def cart_view(items, totals) -> dict:
    return {
        "items": [
            {"product_id": str(i.product_id), "title": _s(getattr(i, "title", "")) or _s(getattr(getattr(i, "product", None), "title", "")),
             "price": money(i.price), "qty": int(i.qty)}
            for i in items
        ],
        "items_count": int(totals.items),
        "total": money(totals.total),
    }


def _order_items_view(items: list[OrderItem]) -> list[dict]:
    out = []
    for it in items:
        cl = it.checklist[0] if getattr(it, "checklist", None) else None
        out.append({
            "id": str(it.id), "title_snap": it.title_snap,
            "price_snap": money(it.price_snap), "qty": int(it.qty),
            "checklist": {"done": bool(cl.done) if cl else False},
        })
    return out


def order_line(it: OrderItem) -> dict:
    return {"title": it.title_snap, "qty": int(it.qty), "price": money(it.price_snap)}


def order_summary(o: Order) -> dict:
    return {
        "number": o.number, "status": o.status, "status_label": _label(o.status),
        "total": money(o.total), "created_at": iso(o.created_at),
        "items": [order_line(i) for i in getattr(o, "items", [])],
        "last_activity_at": iso(o.last_activity_at),
    }


def owner_order_summary(o: Order) -> dict:
    d = order_summary(o)
    checklist = [i.checklist[0] for i in getattr(o, "items", []) if getattr(i, "checklist", None)]
    d.update({
        "customer_name": _s(o.customer_name),
        "customer_phone": _s(o.customer_phone),
        "platform": _s(o.platform),
        "source": _s(o.source),
        "delivery": o.delivery or {},
        "checklist_done": sum(1 for c in checklist if c.done),
        "checklist_total": len(checklist),
    })
    return d


def owner_order_full(o: Order) -> dict:
    tracking = (o.delivery or {}).get("tracking")
    return {
        "number": o.number, "status": o.status, "status_label": _label(o.status),
        "total": money(o.total), "created_at": iso(o.created_at),
        "last_activity_at": iso(o.last_activity_at),
        "items": _order_items_view(list(getattr(o, "items", []))),
        "history": [
            {"from_status": (h.from_status or None), "to_status": h.to_status,
             "actor": h.actor, "note": _s(h.note), "created_at": iso(h.created_at)}
            for h in getattr(o, "history", [])
        ],
        "delivery": o.delivery or {},
        "customer_phone": _s(o.customer_phone),
        "customer_name": _s(o.customer_name),
        "tracking": tracking or None,
    }


def timeline(o: Order, contact: Optional[dict]) -> dict:
    return {
        "number": o.number, "status": o.status, "status_label": _label(o.status),
        "timeline": [
            {"status": h.to_status, "status_label": _label(h.to_status), "at": iso(h.created_at)}
            for h in getattr(o, "history", [])
        ],
        "contact": contact,
    }
