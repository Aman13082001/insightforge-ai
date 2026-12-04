"""Create the retail schema and completed-sales view."""

import sqlalchemy as sa
from alembic import op

revision = "0001_retail_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("customer_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("email", sa.Text, nullable=False),
        sa.Column("region", sa.Text, nullable=False),
        sa.Column("segment", sa.Text, nullable=False),
        sa.Column("joined_on", sa.Date, nullable=False),
        sa.UniqueConstraint("email", name="uq_customers_email"),
        sa.CheckConstraint("customer_id > 0", name="ck_customers_id"),
        sa.CheckConstraint(
            "btrim(name) <> '' AND btrim(region) <> '' AND btrim(segment) <> '' "
            "AND email = lower(email) AND position('@' in email) > 1",
            name="ck_customers_attributes",
        ),
        sa.CheckConstraint("isfinite(joined_on)", name="ck_customers_joined_on"),
    )
    op.create_index("ix_customers_region_segment", "customers", ["region", "segment"])

    op.create_table(
        "products",
        sa.Column("product_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("sku", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("list_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("standard_cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("available_from", sa.Date, nullable=False),
        sa.Column("discontinued_on", sa.Date),
        sa.UniqueConstraint("sku", name="uq_products_sku"),
        sa.CheckConstraint("product_id > 0", name="ck_products_id"),
        sa.CheckConstraint(
            "btrim(sku) <> '' AND btrim(name) <> '' AND btrim(category) <> ''",
            name="ck_products_attributes",
        ),
        sa.CheckConstraint(
            "list_price > 0 AND list_price <> 'NaN'::numeric "
            "AND standard_cost >= 0 AND standard_cost <> 'NaN'::numeric",
            name="ck_products_money",
        ),
        sa.CheckConstraint(
            "isfinite(available_from) AND (discontinued_on IS NULL OR "
            "(isfinite(discontinued_on) AND discontinued_on > available_from))",
            name="ck_products_availability",
        ),
    )
    op.create_index("ix_products_category", "products", ["category"])

    op.create_table(
        "orders",
        sa.Column("order_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("customer_id", sa.Integer, nullable=False),
        sa.Column("order_date", sa.Date, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"], name="fk_orders_customer"),
        sa.CheckConstraint("order_id > 0", name="ck_orders_id"),
        sa.CheckConstraint("isfinite(order_date)", name="ck_orders_date"),
        sa.CheckConstraint("status IN ('completed', 'cancelled')", name="ck_orders_status"),
    )
    op.create_index("ix_orders_date", "orders", ["order_date"])
    op.create_index("ix_orders_customer_date", "orders", ["customer_id", "order_date"])

    op.create_table(
        "order_items",
        sa.Column("order_id", sa.BigInteger, primary_key=True),
        sa.Column("line_number", sa.SmallInteger, primary_key=True),
        sa.Column("product_id", sa.Integer, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("discount_rate", sa.Numeric(5, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.order_id"], name="fk_items_order"),
        sa.ForeignKeyConstraint(["product_id"], ["products.product_id"], name="fk_items_product"),
        sa.UniqueConstraint("order_id", "product_id", name="uq_items_order_product"),
        sa.CheckConstraint("line_number > 0 AND quantity > 0", name="ck_items_quantity"),
        sa.CheckConstraint("discount_rate BETWEEN 0 AND 1", name="ck_items_discount"),
        sa.CheckConstraint(
            "unit_price > 0 AND unit_price <> 'NaN'::numeric "
            "AND unit_cost >= 0 AND unit_cost <> 'NaN'::numeric",
            name="ck_items_money",
        ),
    )
    op.create_index("ix_items_product", "order_items", ["product_id"])

    op.execute("""
        CREATE VIEW retail_sales AS
        SELECT sales.*, revenue - cost AS gross_profit
        FROM (
            SELECT o.order_id, i.line_number, o.order_date, c.customer_id, c.region, c.segment,
                   p.product_id, p.sku, p.category, i.quantity, i.unit_price, i.discount_rate, i.unit_cost,
                   round(i.quantity * i.unit_price * (1 - i.discount_rate), 2) AS revenue,
                   i.quantity * i.unit_cost AS cost
            FROM orders AS o
            JOIN order_items AS i USING (order_id)
            JOIN customers AS c USING (customer_id)
            JOIN products AS p USING (product_id)
            WHERE o.status = 'completed'
        ) AS sales
    """)


def downgrade() -> None:
    op.execute("DROP VIEW retail_sales")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("products")
    op.drop_table("customers")
