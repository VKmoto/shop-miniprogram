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


def _product_media(p: Product) -> list[ProductMedia]:
    """Медиа САМОГО товара (у фасовок свои). Постеры видео — не фото галереи."""
    return [
        m for m in getattr(p, "media", [])
        if not m.is_broken and getattr(m, "variant_id", None) is None
        and not getattr(m, "is_poster", False)
    ]


def _posters_by_video(p: Product) -> dict[int, str]:
    """video_id → url постера (первый кадр, который сделал мессенджер)."""
    out: dict[int, str] = {}
    for m in getattr(p, "media", []):
        if getattr(m, "is_poster", False) and not m.is_broken:
            target = getattr(m, "poster_for_id", None)
            if target:
                out[int(target)] = f"/media/{m.id}"
    return out


def _variants_view(p: Product, media_fn, *, only_active: bool = True) -> list[dict]:
    variants = [
        v for v in getattr(p, "variants", [])
        if (not only_active or getattr(v, "is_active", True))
    ]
    out: list[dict] = []
    for v in variants:
        media = []
        # постеры видео лежат отдельными строками — в галерею фасовки не идут
        posters = {
            int(m.poster_for_id): f"/media/{m.id}"
            for m in getattr(v, "media", [])
            if getattr(m, "is_poster", False) and getattr(m, "poster_for_id", None)
        }
        variant_media = sorted(
            getattr(v, "media", []),
            key=lambda x: (int(getattr(x, "sort_order", 0) or 0), int(x.id)),
        )
        for m in variant_media:
            if m.is_broken or getattr(m, "is_poster", False):
                continue
            # отдаём ОБА поля: галерея товара читает url, карточки — thumbnail_url.
            # Раньше покупателю уходил только thumbnail_url, из-за чего фото
            # фасовки в галерее не показывалось (выглядело как «товар без фото»).
            entry = {
                "id": str(m.id), "kind": m.kind,
                "url": f"/media/{m.id}",
                "thumbnail_url": f"/media/{m.id}",
            }
            if posters.get(int(m.id)):
                entry["poster_url"] = posters[int(m.id)]
            media.append(entry)
        out.append({
            "id": str(v.id),
            "label": v.label,
            "price": money(v.price),
            "stock": v.stock,
            "is_active": bool(getattr(v, "is_active", True)),
            "media": media,
        })
    return out


def _cheapest_variant(p: Product):
    """Самая дешёвая активная фасовка (None — если активных фасовок нет)."""
    variants = [v for v in getattr(p, "variants", []) if getattr(v, "is_active", True)]
    if not variants:
        return None
    return min(variants, key=lambda v: (Decimal(str(v.price)), int(v.id)))


def _min_variant_price(p: Product):
    """Минимальная цена по активным фасовкам (None — если фасовок нет)."""
    variant = _cheapest_variant(p)
    return Decimal(str(variant.price)) if variant is not None else None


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


def _all_media(p: Product, *, editor: bool = False) -> list[dict]:
    """Фото товара + фото ВСЕХ фасовок, без повторов.

    Владелица просила видеть фото фасовок в общем списке «Медиа»: они и есть
    фотографии этого товара, просто привязаны к конкретной фасовке.
    """
    seen: set[str] = set()
    out: list[dict] = []
    posters = _posters_by_video(p)
    # Порядок — как загружала владелица: сначала медиа товара по sort_order,
    # затем медиа фасовок. Видео больше не «прыгает» на обложку само по себе.
    source = sorted(
        list(_product_media(p))
        + [
            m for v in getattr(p, "variants", []) for m in getattr(v, "media", [])
            if not getattr(m, "is_poster", False)
        ],
        key=lambda m: (int(getattr(m, "sort_order", 0) or 0), int(m.id)),
    )
    for m in source:
        if m.is_broken or getattr(m, "is_poster", False):
            continue
        mid = str(m.id)
        if mid in seen:
            continue
        seen.add(mid)
        entry = {
            "id": mid, "kind": m.kind,
            "url": f"/media/{m.id}", "thumbnail_url": f"/media/{m.id}",
        }
        # первый кадр для видео: превью в списках и poster у плеера
        poster = posters.get(int(m.id))
        if poster:
            entry["poster_url"] = poster
        var_id = getattr(m, "variant_id", None)
        if var_id:
            label = next(
                (v.label for v in getattr(p, "variants", []) if v.id == var_id), ""
            )
            entry["variant_id"] = str(var_id)
            entry["variant_label"] = label
        if editor:
            entry["sort_order"] = int(getattr(m, "sort_order", 0) or 0)
        out.append(entry)
    return out


def catalog_product(p: Product) -> dict:
    """Карточка каталога.

    Цена — «от» минимальной по активным фасовкам; обложка — ПЕРВОЕ фото из
    общего списка (фото товара + фото фасовок): иначе товар, у которого фото
    загружены только к фасовкам, выглядел в каталоге без картинки.
    Отдаём до 5 фото — этого хватает для свайпа по обложке.
    """
    min_price = _min_variant_price(p)
    default_variant = _cheapest_variant(p)
    return {
        "id": str(p.id), "title": p.title,
        "price": money(min_price if min_price is not None else p.price),
        "has_variants": min_price is not None,
        # быстрый «+» в каталоге кладёт в корзину именно самую дешёвую фасовку;
        # без variant_id корзина не знала бы её название и показывала только цену
        "default_variant_id": str(default_variant.id) if default_variant is not None else "",
        "category_id": "" if p.category_id is None else str(p.category_id),
        # обложка = первое медиа (фото или видео): видео карточка умеет
        # показывать первым кадром, иначе ролик «пропадал» из каталога
        "media": _all_media(p)[:5],
    }


def product_full(p: Product) -> dict:
    return {
        "id": str(p.id), "title": p.title, "description": _s(p.description),
        "price": money(p.price), "stock": p.stock,
        "has_variants": bool(_variants_view(p, media_ref)),
        # фасовки: покупатель набирает количество по каждой отдельно
        "variants": _variants_view(p, media_ref),
        "category_id": "" if p.category_id is None else str(p.category_id),
        # галерея = фото товара + фото фасовок (у фасовки может не быть своего —
        # тогда она показывает фото товара)
        "media": _all_media(p),
    }


def owner_product(p: Product) -> dict:
    d = product_full(p)
    # админке нужны и выключенные фасовки, и фото фасовок в полном виде
    d["variants"] = _variants_view(p, media_full, only_active=False)
    d["media"] = _all_media(p, editor=True)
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
    # В списке состав не показываем и не загружаем — только итог и статус.
    d = {
        "number": o.number, "status": o.status, "status_label": _label(o.status),
        "total": money(o.total), "created_at": iso(o.created_at),
        "last_activity_at": iso(o.last_activity_at), "items": [],
    }
    # В списке чек-лист приходит числами из агрегата (без загрузки позиций
    # с галочками), поэтому сначала берём их, а фолбэк — по загруженным items.
    total = getattr(o, "checklist_total", None)
    done = getattr(o, "checklist_done", None)
    if total is None:
        checklist = [i.checklist[0] for i in getattr(o, "items", []) if getattr(i, "checklist", None)]
        total = len(checklist)
        done = sum(1 for c in checklist if c.done)
    d.update({
        "customer_name": _s(o.customer_name),
        "customer_phone": _s(o.customer_phone),
        "platform": _s(o.platform),
        "source": _s(o.source),
        "delivery": o.delivery or {},
        "checklist_done": int(done or 0),
        "checklist_total": int(total or 0),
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
        "paid": bool(getattr(o, "paid", False)),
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
