from decimal import Decimal, ROUND_HALF_UP
from typing import NamedTuple

CENT = Decimal("0.01")


class Financials(NamedTuple):
    revenue: Decimal
    cost: Decimal
    gross_profit: Decimal


def money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def line_financials(quantity: int, unit_price: Decimal, discount_rate: Decimal, unit_cost: Decimal) -> Financials:
    revenue = money(quantity * unit_price * (1 - discount_rate))
    cost = money(quantity * unit_cost)
    return Financials(revenue, cost, revenue - cost)
