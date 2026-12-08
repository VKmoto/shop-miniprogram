"""Расчёт корзины и сумм заказа.

Чистые функции без доступа к БД: вход — цены и количества, выход — сумма.
Цены храним в копейках (Decimal с 2 знаками), никогда float: деньги должны
сходиться до копейки при любой последовательности сложений.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

ZERO = Decimal("0.00")

# Защита от абсурда (ошибка фронта / бот): разумные пределы на позицию.
MAX_QTY_PER_LINE = 999
MAX_LINES = 100


def money(value: Decimal | int | str) -> Decimal:
    """Нормализовать деньги: ровно 2 знака, округление до копейки."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CartLine:
    product_id: int
    title: str
    price: Decimal
    qty: int
    # фасовка (если товар продаётся вариантами): нужна, чтобы в заказе было
    # видно «Шоколад · 1 кг», а не просто «Шоколад»
    variant_id: Optional[int] = None
    variant_label: str = ""


@dataclass(frozen=True)
class CartTotals:
    lines: int
    items: int
    total: Decimal


class CartError(ValueError):
    pass


def validate_line(price: Decimal, qty: int) -> None:
    if qty < 1 or qty > MAX_QTY_PER_LINE:
        raise CartError(f"недопустимое количество: {qty}")
    if price < ZERO:
        raise CartError(f"отрицательная цена: {price}")


def cart_totals(lines: list[CartLine]) -> CartTotals:
    """Сумма корзины. Пустая корзина — ошибка: заказывать нечего."""
    if not lines:
        raise CartError("корзина пуста")
    if len(lines) > MAX_LINES:
        raise CartError(f"слишком много позиций: {len(lines)} > {MAX_LINES}")
    total = ZERO
    items = 0
    for line in lines:
        validate_line(line.price, line.qty)
        total += money(line.price) * line.qty
        items += line.qty
    return CartTotals(lines=len(lines), items=items, total=money(total))
