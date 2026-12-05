SCHEMA = "public"
VIEW = "retail_sales"
DIMENSIONS = ("order_date", "region", "segment", "sku", "category")
KEYS = ("order_id", "customer_id", "product_id")
MEASURES = ("quantity", "unit_price", "discount_rate", "unit_cost", "revenue", "cost", "gross_profit")
COLUMNS = frozenset((*DIMENSIONS, *KEYS, *MEASURES))
# SKU uniquely identifies a product in the retail catalog and is safe to return.
PRODUCT_DIMENSION = "sku"

CATALOG_PROMPT = (
    "public.retail_sales is one row per completed order line (USD). "
    "Columns: order_date (date), region, segment, sku, category (text), order_id, customer_id, product_id "
    "(internal integers used for grouping and counting), quantity (int), unit_price, discount_rate, unit_cost, "
    "revenue, cost, gross_profit (numeric). Revenue is line quantity times net price rounded to cents. "
    "Cost is quantity times unit_cost. Profit is revenue minus cost. Sum the line amounts. "
    "Orders and purchasers require distinct IDs. Order value is SUM(revenue)/NULLIF(COUNT(DISTINCT order_id),0). "
    "Weighted discount is SUM(quantity*discount_rate)/NULLIF(SUM(quantity),0). Discount rates are fractions. "
    "Gross margin uses SUM(gross_profit)/NULLIF(SUM(revenue),0). Cast to numeric for count-based ratios."
)
