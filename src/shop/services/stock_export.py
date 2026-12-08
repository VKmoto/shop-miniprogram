"""Выгрузка остатков: строки для экрана и CSV-файл для Excel/бота.

Понадобилось владелице: увидеть все остатки в одном окне и забрать их файлом
(себе на компьютер или в личку бота).

Формат CSV: разделитель `;` и BOM — иначе русский Excel открывает файл
«кракозябрами» и валит всё в одну колонку.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any, Iterable

HEADER = ["Товар", "Фасовка", "Цена, ₽", "Остаток", "Статус"]


def stock_rows(products: Iterable[Any]) -> list[dict]:
    """Плоский список строк остатков: товар + его фасовки (или сам товар).

    Товар с фасовками даёт строку на каждую фасовку (жёлтая зона: остаток
    ведётся по фасовке). Товар без фасовок — одну строку с ценой товара.
    """
    rows: list[dict] = []
    for p in products:
        variants = [v for v in getattr(p, "variants", []) if getattr(v, "is_active", True)]
        if not variants:
            rows.append({
                "product_id": str(p.id),
                "title": p.title,
                "variant": "",
                "price": str(p.price),
                "stock": p.stock,
                "is_active": bool(p.is_active),
            })
            continue
        for v in variants:
            rows.append({
                "product_id": str(p.id),
                "title": p.title,
                "variant": v.label,
                "price": str(v.price),
                "stock": v.stock,
                "is_active": bool(p.is_active),
            })
    return rows


def _stock_text(value) -> str:
    if value is None:
        return "под заказ"
    if int(value) <= 0:
        return "нет в наличии"
    return str(int(value))


def build_stock_csv(rows: list[dict]) -> str:
    """CSV с BOM и `;` — открывается в Excel без танцев с кодировкой."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(HEADER)
    for row in rows:
        writer.writerow([
            row.get("title", ""),
            row.get("variant", "") or "—",
            row.get("price", ""),
            _stock_text(row.get("stock")),
            "скрыт" if not row.get("is_active", True) else "",
        ])
    return "\ufeff" + buf.getvalue()


def stock_filename(now: datetime | None = None) -> str:
    """Имя файла: остатки-2026-12-09.csv (дата — по Москве)."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    return f"stock-{stamp}.csv"
