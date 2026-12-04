from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from app.analytics.calculations import Aggregate, rounded
from app.analytics.queries import CatalogProduct
from app.analytics.schemas import (
    ComparisonPeriods, Decomposition, ProductContribution, ProductStatus, ProfitComponents,
    RevenueComponents, SellingPriceDetail,
)

ENTRY_EXIT_FIELDS = {
    "launched": "new_product_effect",
    "discontinued": "discontinued_product_effect",
    "current_only": "current_only_effect",
    "previous_only": "previous_only_effect",
}


@dataclass(frozen=True)
class Effects:
    status: ProductStatus
    revenue: dict[str, Fraction]
    profit: dict[str, Fraction]
    selling_price_detail: dict[str, Fraction]


def product_effects(
    before: Aggregate, after: Aggregate, product: CatalogProduct, periods: ComparisonPeriods,
) -> Effects:
    q0, q1 = before.units_sold, after.units_sold
    if not q0 or not q1:
        previous = periods.previous
        current = periods.current
        if q1:
            status = "launched" if previous.end_date < product.available_from <= current.end_date else "current_only"
        else:
            retired = product.discontinued_on
            status = "discontinued" if retired and previous.start_date < retired <= current.end_date else "previous_only"
        field = ENTRY_EXIT_FIELDS[status]
        return Effects(
            status, {field: Fraction(after.revenue - before.revenue)},
            {field: Fraction(after.gross_profit - before.gross_profit)}, {},
        )

    p0, p1 = Fraction(before.revenue) / q0, Fraction(after.revenue) / q1
    c0, c1 = Fraction(before.total_cost) / q0, Fraction(after.total_cost) / q1
    list0, list1 = Fraction(before.list_value) / q0, Fraction(after.list_value) / q1
    quantity_change = q1 - q0
    price_effect = (p1 - p0) * q1
    list_price_effect = (list1 - list0) * q1
    return Effects(
        "shared",
        {"volume_effect": quantity_change * p0, "price_effect": price_effect},
        {"volume_effect": quantity_change * (p0 - c0), "selling_price_effect": price_effect,
         "unit_cost_effect": (c0 - c1) * q1},
        {"list_price_effect": list_price_effect, "discount_effect": price_effect - list_price_effect},
    )


def reconciled(model, effects: dict[str, Fraction], target: Fraction):
    if sum(effects.values()) != target:
        raise ArithmeticError("Unrounded decomposition does not reconcile")
    values = {field: rounded(effects.get(field, Fraction(0))) for field in model.model_fields if field != "rounding_residual"}
    return model(**values, rounding_residual=rounded(target) - sum(values.values()))


def decompose(
    before: dict[int, Aggregate], after: dict[int, Aggregate], catalog: dict[int, CatalogProduct],
    periods: ComparisonPeriods, limit: int,
) -> Decomposition:
    revenue_total = Fraction(0)
    cost_total = Fraction(0)
    profit_total = Fraction(0)
    revenue_sum, profit_sum, selling_sum = Counter(), Counter(), Counter()
    products = []

    for product_id in sorted(before.keys() | after.keys()):
        old, new = before.get(product_id, Aggregate()), after.get(product_id, Aggregate())
        product = catalog[product_id]
        effects = product_effects(old, new, product, periods)
        revenue_change = Fraction(new.revenue - old.revenue)
        profit_change = Fraction(new.gross_profit - old.gross_profit)
        revenue_total += revenue_change
        profit_total += profit_change
        cost_total += Fraction(new.total_cost - old.total_cost)
        revenue_sum.update(effects.revenue)
        profit_sum.update(effects.profit)
        selling_sum.update(effects.selling_price_detail)

        products.append(ProductContribution(
            product_id=product_id, sku=product.sku, status=effects.status,
            available_from=product.available_from, discontinued_on=product.discontinued_on,
            previous_quantity=old.units_sold, current_quantity=new.units_sold,
            previous_effective_price=rounded(Fraction(old.revenue) / old.units_sold, 6) if old.units_sold else None,
            current_effective_price=rounded(Fraction(new.revenue) / new.units_sold, 6) if new.units_sold else None,
            revenue_change=rounded(revenue_change), gross_profit_change=rounded(profit_change),
            revenue=reconciled(RevenueComponents, effects.revenue, revenue_change),
            profit=reconciled(ProfitComponents, effects.profit, profit_change),
            selling_price_detail=reconciled(
                SellingPriceDetail, effects.selling_price_detail, effects.profit.get("selling_price_effect", Fraction(0)),
            ),
        ))

    products.sort(key=lambda row: (-max(abs(row.revenue_change), abs(row.gross_profit_change)), row.product_id))
    return Decomposition(
        revenue_change=rounded(revenue_total), total_cost_change=rounded(cost_total), gross_profit_change=rounded(profit_total),
        revenue=reconciled(RevenueComponents, revenue_sum, revenue_total),
        profit=reconciled(ProfitComponents, profit_sum, profit_total),
        selling_price_detail=reconciled(SellingPriceDetail, selling_sum, profit_sum["selling_price_effect"]),
        product_count=len(products), products=products[:limit],
    )
