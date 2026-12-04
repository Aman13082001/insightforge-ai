from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import accumulate
from random import Random
from typing import NamedTuple

from app.retail.config import GeneratorConfig, MonthWindow, month_start
from app.retail.dimensions import CATEGORIES, REGIONS, SEGMENTS
from app.retail.finance import Financials, line_financials, money

FIRST_NAMES = ("Avery", "Cameron", "Drew", "Emery", "Jordan", "Morgan", "Quinn", "Reese", "Rowan", "Taylor")
LAST_NAMES = ("Bennett", "Chen", "Diaz", "Hassan", "Kim", "Murphy", "Patel", "Rivera", "Shah", "Wilson")
BRANDS = ("Aster", "Cedar", "Fieldstone", "Lumen", "Marlin", "Northline", "Sable", "Verde")
CATALOG = {
    "Electronics": (("Bluetooth Speaker", 2299, 14999), ("Earbuds", 1599, 19999), ("Charging Dock", 1299, 6499)),
    "Home & Kitchen": (("Cookware Set", 3699, 26999), ("Kettle", 1899, 8999), ("Storage Set", 999, 3999)),
    "Apparel": (("Cotton Tee", 1299, 3499), ("Fleece Jacket", 3499, 12999), ("Everyday Socks", 499, 2199)),
    "Sports & Outdoors": (("Day Pack", 2399, 13999), ("Training Mat", 1899, 7499), ("Travel Bottle", 999, 4599)),
    "Beauty & Personal Care": (("Face Cleanser", 799, 3999), ("Body Lotion", 699, 3499), ("Care Kit", 1699, 9999)),
}
SEASONAL_WEIGHTS = (89, 82, 98, 100, 104, 106, 110, 111, 108, 118, 151, 169)
CATEGORY_WEIGHTS = {
    "Consumer": (23, 22, 26, 15, 14),
    "Small Business": (30, 28, 12, 12, 18),
    "Enterprise": (38, 25, 11, 10, 16),
}
UNIT_WEIGHTS = {
    "Consumer": ((1, 2, 3, 4), (73, 20, 6, 1)),
    "Small Business": ((1, 2, 3, 5, 8), (32, 35, 21, 9, 3)),
    "Enterprise": ((1, 2, 4, 8, 12), (18, 28, 32, 17, 5)),
}
BASKET_WEIGHTS = {
    "Consumer": (38, 34, 18, 8, 2),
    "Small Business": (21, 32, 28, 14, 5),
    "Enterprise": (13, 28, 29, 20, 10),
}
RATE_SCALE = Decimal("0.0001")


class Customer(NamedTuple):
    customer_id: int
    name: str
    email: str
    region: str
    segment: str
    joined_on: date


class Product(NamedTuple):
    product_id: int
    sku: str
    name: str
    category: str
    list_price: Decimal
    standard_cost: Decimal
    available_from: date
    discontinued_on: date | None


class Order(NamedTuple):
    order_id: int
    customer_id: int
    order_date: date
    status: str


class OrderItem(NamedTuple):
    order_id: int
    line_number: int
    product_id: int
    quantity: int
    unit_price: Decimal
    discount_rate: Decimal
    unit_cost: Decimal


type ProductChoices = dict[str, tuple[list[Product], list[float]]]


@dataclass
class Dataset:
    customers: list[Customer]
    products: list[Product]
    orders: list[Order]
    order_items: list[OrderItem]
    scenario_targets: dict

    def financial_totals(self) -> Financials:
        cancelled = {order.order_id for order in self.orders if order.status == "cancelled"}
        revenue = cost = Decimal("0.00")
        for item in self.order_items:
            if item.order_id not in cancelled:
                amount = line_financials(item.quantity, item.unit_price, item.discount_rate, item.unit_cost)
                revenue += amount.revenue
                cost += amount.cost
        return Financials(revenue, cost, revenue - cost)


def generate_customers(config: GeneratorConfig, rng: Random) -> list[Customer]:
    customers = []
    history_days = (config.end_date_exclusive - config.start_date).days
    for customer_id in range(1, config.customers + 1):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        segment = rng.choices(SEGMENTS, weights=(74, 21, 5))[0]
        if customer_id <= len(REGIONS):
            region = REGIONS[customer_id - 1]
            joined_on = config.start_date - timedelta(days=rng.randint(1, 1100))
        else:
            region = rng.choices(REGIONS, weights=(23, 26, 24, 27))[0]
            days_from_start = rng.randint(0, history_days - 1) if rng.randrange(5) == 0 else -rng.randint(1, 1100)
            joined_on = config.start_date + timedelta(days=days_from_start)
        email = f"{first}.{last}.{customer_id}@example.test".lower()
        customers.append(Customer(customer_id, f"{first} {last}", email, region, segment, joined_on))
    return customers


def generate_products(config: GeneratorConfig, rng: Random) -> list[Product]:
    lifecycle = config.scenarios.product_lifecycle
    new_count = int(config.products * lifecycle.new_fraction)
    discontinued_count = int(config.products * lifecycle.discontinued_fraction)
    changing_products = []
    if lifecycle.enabled:
        changing_products = rng.sample(
            range(len(CATEGORIES) + 1, config.products + 1), new_count + discontinued_count,
        )
    launches = set(changing_products[:new_count])
    discontinuations = set(changing_products[new_count:])

    products = []
    for product_id in range(1, config.products + 1):
        category = CATEGORIES[(product_id - 1) % len(CATEGORIES)]
        family, low, high = rng.choice(CATALOG[category])
        list_price = money(Decimal(rng.randint(low, high)) / 100)
        standard_cost = money(list_price * Decimal(rng.randint(48, 71)) / 100)
        available = config.start_date - timedelta(days=rng.randint(45, 1100))
        discontinued = None
        if product_id in launches:
            available = month_start(config.start_date, rng.randint(lifecycle.launch.first, lifecycle.launch.last) - 1)
        if product_id in discontinuations:
            discontinued = month_start(config.start_date, rng.randint(lifecycle.discontinue.first, lifecycle.discontinue.last) - 1)
        name = f"{rng.choice(BRANDS)} {family} {product_id}"
        products.append(Product(
            product_id, f"SKU-{product_id:05d}", name, category, list_price, standard_cost, available, discontinued,
        ))
    return products


def monthly_order_counts(config: GeneratorConfig) -> list[int]:
    weights = [
        SEASONAL_WEIGHTS[month_start(config.start_date, offset).month - 1] * (1000 + 8 * offset)
        for offset in range(config.months)
    ]
    weight_sum = sum(weights)
    allocations = [divmod(config.orders * weight, weight_sum) for weight in weights]
    counts = [count for count, _ in allocations]
    by_remainder = sorted(range(config.months), key=lambda index: allocations[index][1], reverse=True)
    for index in by_remainder[:config.orders - sum(counts)]:
        counts[index] += 1
    return counts


def customer_weights(customers: list[Customer], config: GeneratorConfig, month: int) -> list[float]:
    decline = config.scenarios.regional_decline
    growth = config.scenarios.growth_with_profit_decline
    frequency = {"Consumer": 1.0, "Small Business": 1.35, "Enterprise": 1.75}
    weights = []
    for customer in customers:
        weight = frequency[customer.segment]
        if decline.enabled and decline.region == customer.region and decline.window.includes(month):
            weight *= float(decline.order_weight_multiplier)
        if growth.enabled and growth.region == customer.region and growth.window.includes(month):
            weight *= float(growth.order_weight_multiplier)
        weights.append(weight)
    return weights


def product_choices(
    products: list[Product], popularity: dict[int, float], target_ids: set[int], config: GeneratorConfig, month: int,
) -> ProductChoices:
    demand = config.scenarios.demand_fluctuation
    multiplier = 1.0
    if demand.enabled and demand.surge.includes(month):
        multiplier = float(demand.surge_multiplier)
    elif demand.enabled and demand.slowdown.includes(month):
        multiplier = float(demand.slowdown_multiplier)
    categories = defaultdict(list)
    for product in products:
        categories[product.category].append(product)
    return {
        category: (choices, list(accumulate(
            popularity[product.product_id] * (multiplier if product.product_id in target_ids else 1.0)
            for product in choices
        )))
        for category, choices in categories.items()
    }


def generate_items(
    order: Order, customer: Customer, products: list[Product], choices: ProductChoices,
    config: GeneratorConfig, month: int, rng: Random,
) -> Iterator[OrderItem]:
    discount_scenario = config.scenarios.discount_decline
    growth = config.scenarios.growth_with_profit_decline
    in_growth_region = growth.enabled and growth.region == customer.region and growth.window.includes(month)
    price_factor = Decimal(1000 + 2 * (month - 1)) / 1000
    cost_factor = Decimal(1000 + 3 * (month - 1)) / 1000
    if in_growth_region:
        cost_factor *= growth.unit_cost_multiplier

    item_count = min(len(products), rng.choices((1, 2, 3, 4, 5), BASKET_WEIGHTS[customer.segment])[0])
    quantities, quantity_weights = UNIT_WEIGHTS[customer.segment]
    selected = set()
    for line_number in range(1, item_count + 1):
        category = rng.choices(CATEGORIES, CATEGORY_WEIGHTS[customer.segment])[0]
        category_products, cumulative_weights = choices[category]
        product = rng.choices(category_products, cum_weights=cumulative_weights)[0]
        if product.product_id in selected:
            product = rng.choice([candidate for candidate in products if candidate.product_id not in selected])
        selected.add(product.product_id)

        quantity = rng.choices(quantities, quantity_weights)[0]
        discount = Decimal(rng.choice((0, 0, 0, 300, 500, 800, 1000, 1500))) * RATE_SCALE
        if order.order_date.month in (11, 12):
            discount += Decimal(rng.choice((0, 0, 250, 500))) * RATE_SCALE
        if discount_scenario.enabled and discount_scenario.category == product.category and discount_scenario.window.includes(month):
            discount += discount_scenario.additional_discount
        yield OrderItem(
            order.order_id, line_number, product.product_id, quantity,
            money(product.list_price * price_factor), min(discount, Decimal("0.8500")).quantize(RATE_SCALE),
            money(product.standard_cost * cost_factor),
        )


def window_dates(config: GeneratorConfig, window: MonthWindow) -> dict[str, str]:
    return {
        "start": month_start(config.start_date, window.first - 1).isoformat(),
        "end_exclusive": month_start(config.start_date, window.last).isoformat(),
    }


def scenario_targets(config: GeneratorConfig, products: list[Product], target_ids: set[int]) -> dict:
    targets = {}
    for name in ("regional_decline", "discount_decline", "growth_with_profit_decline"):
        scenario = getattr(config.scenarios, name)
        if scenario.enabled:
            targets[name] = window_dates(config, scenario.window)
    if config.scenarios.demand_fluctuation.enabled:
        demand = config.scenarios.demand_fluctuation
        targets["demand_fluctuation"] = {
            "skus": [product.sku for product in products if product.product_id in target_ids],
            "surge": window_dates(config, demand.surge),
            "slowdown": window_dates(config, demand.slowdown),
        }
    if config.scenarios.product_lifecycle.enabled:
        targets["product_lifecycle"] = {
            "launches": {
                product.sku: product.available_from.isoformat()
                for product in products if product.available_from >= config.start_date
            },
            "discontinuations": {
                product.sku: product.discontinued_on.isoformat()
                for product in products if product.discontinued_on is not None
            },
        }
    return targets


def generate_dataset(config: GeneratorConfig) -> Dataset:
    rng = Random(config.seed)
    customers = generate_customers(config, rng)
    products = generate_products(config, rng)
    demand = config.scenarios.demand_fluctuation
    candidates = [
        product.product_id for product in products
        if product.category == demand.category
        and product.available_from < config.start_date
        and product.discontinued_on is None
    ]
    target_ids = set(rng.sample(candidates, min(demand.sku_count, len(candidates)))) if demand.enabled else set()
    popularity = {product.product_id: rng.randint(20, 160) / 100 for product in products}
    orders = []
    items = []

    for month, count in enumerate(monthly_order_counts(config), start=1):
        if count == 0:
            continue
        start = month_start(config.start_date, month - 1)
        end = month_start(config.start_date, month)
        days = [start + timedelta(days=offset) for offset in range((end - start).days)]
        day_weights = [135 if day.weekday() >= 4 else 100 for day in days]
        order_dates = sorted(rng.choices(days, weights=day_weights, k=count))
        active_customers = [customer for customer in customers if customer.joined_on <= start]
        customers_for_orders = rng.choices(
            active_customers, weights=customer_weights(active_customers, config, month), k=count,
        )
        active_products = [
            product for product in products
            if product.available_from <= start and (product.discontinued_on is None or product.discontinued_on > start)
        ]
        choices = product_choices(active_products, popularity, target_ids, config, month)
        cancellation_rate = 4 if start.month in (11, 12) else 3

        for order_date, customer in zip(order_dates, customers_for_orders, strict=True):
            status = "cancelled" if rng.randrange(100) < cancellation_rate else "completed"
            order = Order(len(orders) + 1, customer.customer_id, order_date, status)
            orders.append(order)
            items.extend(generate_items(order, customer, active_products, choices, config, month, rng))

    return Dataset(customers, products, orders, items, scenario_targets(config, products, target_ids))
