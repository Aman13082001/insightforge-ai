from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.retail.dimensions import CATEGORIES, REGIONS, Category, Region


def month_start(start: date, offset: int) -> date:
    year_offset, month_index = divmod(start.month - 1 + offset, 12)
    return date(start.year + year_offset, month_index + 1, 1)


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MonthWindow(ConfigModel):
    first: int = Field(ge=1)
    last: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_order(self) -> "MonthWindow":
        if self.last < self.first:
            raise ValueError("last month must be at or after first month")
        return self

    def includes(self, month: int) -> bool:
        return self.first <= month <= self.last


class RegionalDecline(ConfigModel):
    enabled: bool = True
    region: Region = "West"
    window: MonthWindow = MonthWindow(first=21, last=24)
    order_weight_multiplier: Decimal = Field(default=Decimal("0.46"), gt=0, lt=1)


class DiscountDecline(ConfigModel):
    enabled: bool = True
    category: Category = "Home & Kitchen"
    window: MonthWindow = MonthWindow(first=15, last=18)
    additional_discount: Decimal = Field(default=Decimal("0.24"), gt=0, le=Decimal("0.85"), decimal_places=4)


class DemandFluctuation(ConfigModel):
    enabled: bool = True
    category: Category = "Electronics"
    sku_count: int = Field(default=14, ge=1)
    surge: MonthWindow = MonthWindow(first=7, last=9)
    slowdown: MonthWindow = MonthWindow(first=10, last=12)
    surge_multiplier: Decimal = Field(default=Decimal("2.60"), gt=1, le=100)
    slowdown_multiplier: Decimal = Field(default=Decimal("0.38"), gt=0, lt=1)

    @model_validator(mode="after")
    def validate_windows(self) -> "DemandFluctuation":
        if self.enabled and self.surge.last >= self.slowdown.first:
            raise ValueError("the demand surge must end before the slowdown begins")
        return self


class ProductLifecycle(ConfigModel):
    enabled: bool = True
    new_fraction: Decimal = Field(default=Decimal("0.10"), ge=0, le=1)
    discontinued_fraction: Decimal = Field(default=Decimal("0.08"), ge=0, le=1)
    launch: MonthWindow = MonthWindow(first=13, last=17)
    discontinue: MonthWindow = MonthWindow(first=18, last=22)


class GrowthWithProfitDecline(ConfigModel):
    enabled: bool = True
    region: Region = "South"
    window: MonthWindow = MonthWindow(first=21, last=24)
    order_weight_multiplier: Decimal = Field(default=Decimal("1.52"), gt=1, le=100)
    unit_cost_multiplier: Decimal = Field(default=Decimal("1.52"), gt=1, le=100)


class Scenarios(ConfigModel):
    regional_decline: RegionalDecline = RegionalDecline()
    discount_decline: DiscountDecline = DiscountDecline()
    demand_fluctuation: DemandFluctuation = DemandFluctuation()
    product_lifecycle: ProductLifecycle = ProductLifecycle()
    growth_with_profit_decline: GrowthWithProfitDecline = GrowthWithProfitDecline()


class GeneratorConfig(ConfigModel):
    seed: int = 202601
    customers: int = Field(default=5000, ge=len(REGIONS))
    products: int = Field(default=500, ge=len(CATEGORIES))
    orders: int = Field(default=50000, ge=1)
    start_date: date = date(2024, 1, 1)
    months: int = Field(default=24, ge=1)
    scenarios: Scenarios = Scenarios()

    @property
    def end_date_exclusive(self) -> date:
        return month_start(self.start_date, self.months)

    @model_validator(mode="after")
    def validate_history(self) -> "GeneratorConfig":
        if self.start_date.day != 1:
            raise ValueError("start_date must be the first day of a month")
        try:
            self.start_date - timedelta(days=1200)
            month_start(self.start_date, self.months)
        except (OverflowError, ValueError):
            raise ValueError("start_date and months must leave room for customer and product history") from None
        for name in Scenarios.model_fields:
            scenario = getattr(self.scenarios, name)
            if scenario.enabled:
                for field in type(scenario).model_fields:
                    window = getattr(scenario, field)
                    if isinstance(window, MonthWindow) and window.last > self.months:
                        raise ValueError(f"scenarios.{name}.{field} ends after the configured history")
        lifecycle = self.scenarios.product_lifecycle
        if lifecycle.enabled:
            changing_products = (
                int(self.products * lifecycle.new_fraction) + int(self.products * lifecycle.discontinued_fraction)
            )
            if changing_products > self.products - len(CATEGORIES):
                raise ValueError("product lifecycle must leave at least one permanent product in each category")
        return self
