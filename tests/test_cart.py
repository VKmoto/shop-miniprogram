"""Корзина и деньги: копейки сходятся, мусор не проходит."""
from decimal import Decimal

import pytest

from shop.domain.cart import (
    CartError,
    CartLine,
    MAX_LINES,
    MAX_QTY_PER_LINE,
    cart_totals,
    money,
)


def line(pid=1, price="100.00", qty=1, title="Товар"):
    return CartLine(product_id=pid, title=title, price=Decimal(price), qty=qty)


def test_money_two_places_rounding():
    assert money(100) == Decimal("100.00")
    assert money("10.005") == Decimal("10.01")   # ROUND_HALF_UP
    assert money("10.004") == Decimal("10.00")
    assert money("0.1") + money("0.2") == money("0.30")  # float бы дал 0.30000000000000004


def test_simple_total():
    totals = cart_totals([line(price="199.90", qty=3)])
    assert totals.total == Decimal("599.70")
    assert totals.items == 3 and totals.lines == 1


def test_many_small_lines_sum_exactly():
    # 100 позиций по 0.07 → ровно 7.00 (float дал бы хвост)
    totals = cart_totals([line(pid=i, price="0.07", qty=1) for i in range(100)])
    assert totals.total == Decimal("7.00")


def test_empty_cart_rejected():
    with pytest.raises(CartError):
        cart_totals([])


def test_negative_price_rejected():
    with pytest.raises(CartError):
        cart_totals([line(price="-1.00")])


def test_zero_qty_rejected():
    with pytest.raises(CartError):
        cart_totals([line(qty=0)])


def test_absurd_qty_rejected():
    with pytest.raises(CartError):
        cart_totals([line(qty=MAX_QTY_PER_LINE + 1)])


def test_absurd_line_count_rejected():
    with pytest.raises(CartError):
        cart_totals([line(pid=i) for i in range(MAX_LINES + 1)])
