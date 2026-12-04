BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

WITH ref_lines AS (
    SELECT o.order_id, o.order_date AS day, c.customer_id, c.region, c.segment,
           p.category, p.sku, p.product_id, i.quantity AS units, i.discount_rate AS discount,
           i.unit_price AS price, i.quantity * i.unit_cost AS line_cost,
           ROUND(i.quantity * i.unit_price * (1::numeric - i.discount_rate), 2) AS line_net
    FROM public.orders o
    JOIN public.order_items i ON i.order_id = o.order_id
    JOIN public.customers c ON c.customer_id = o.customer_id
    JOIN public.products p ON p.product_id = i.product_id
    WHERE o.status = 'completed'
), published AS (
    SELECT order_id, order_date, customer_id, region, segment, category, sku, product_id,
           quantity, discount_rate, unit_price, cost, revenue
    FROM public.retail_sales
), missing AS (
    SELECT * FROM ref_lines EXCEPT ALL SELECT * FROM published
), extra AS (
    SELECT * FROM published EXCEPT ALL SELECT * FROM ref_lines
)
SELECT (SELECT COUNT(*) FROM ref_lines) AS reference_lines,
       (SELECT COUNT(*) FROM published) AS view_lines,
       (SELECT COUNT(*) FROM missing) AS reference_only,
       (SELECT COUNT(*) FROM extra) AS view_only;

ROLLBACK;
