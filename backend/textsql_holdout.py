"""Phase 7 frozen holdout. Reference SQL runs only in the evaluation harness."""

from evaluate_textsql import Case

HOLDOUT = (
    Case("How many distinct purchasers ordered on Sundays in Q2 2024?",
         "SELECT COUNT(DISTINCT customer_id) FROM details WHERE day BETWEEN '2024-04-01' AND '2024-06-30' AND EXTRACT(DOW FROM day)=0"),
    Case("Show each category's share of West revenue in Q3 2024 as a percentage with two decimal places. Return category then percentage.",
         """, period_rows AS (SELECT * FROM details WHERE region='West' AND day BETWEEN '2024-07-01' AND '2024-09-30'),
         total AS (SELECT SUM(sales) AS amount FROM period_rows)
         SELECT category, ROUND(100*SUM(sales)/total.amount,2) FROM period_rows CROSS JOIN total GROUP BY category,total.amount"""),
    Case("How many customers purchased in both March 2024 and November 2025?",
         """, overlap AS (SELECT customer_id FROM details WHERE day BETWEEN '2024-03-01' AND '2024-03-31'
         INTERSECT SELECT customer_id FROM details WHERE day BETWEEN '2025-11-01' AND '2025-11-30') SELECT COUNT(*) FROM overlap"""),
    Case("What was average revenue per order in 2024 for customers with at least four distinct completed orders? Round to cents.",
         """, order_totals AS (SELECT customer_id,order_id,SUM(sales) AS amount FROM details WHERE EXTRACT(YEAR FROM day)=2024 GROUP BY 1,2),
         qualified AS (SELECT customer_id FROM order_totals GROUP BY customer_id HAVING COUNT(*)>=4)
         SELECT ROUND(AVG(amount),2) FROM order_totals JOIN qualified USING (customer_id)"""),
    Case("Return month start date, category, and gross profit for the top four month and category pairs by gross profit in 2024.",
         "SELECT DATE_TRUNC('month',day)::date,category,SUM(sales-cost) AS profit FROM details WHERE EXTRACT(YEAR FROM day)=2024 GROUP BY 1,2 ORDER BY profit DESC LIMIT 4", True),
    Case("Show the unit-weighted discount percentage for weekday order lines in 2024 rounded to three decimals.",
         """, weekday_rows AS (SELECT qty,discount FROM details WHERE EXTRACT(YEAR FROM day)=2024 AND EXTRACT(DOW FROM day) BETWEEN 1 AND 5),
         weights AS (SELECT SUM(qty) AS all_units FROM weekday_rows)
         SELECT ROUND(SUM(100*discount*qty/all_units),3) FROM weekday_rows CROSS JOIN weights"""),
    Case("In Q2 2024 count the completed orders whose revenue totaled at least $300.",
         """, large_orders AS (SELECT order_id FROM details WHERE day BETWEEN '2024-04-01' AND '2024-06-30'
         GROUP BY order_id HAVING SUM(sales)>=300) SELECT COUNT(*) FROM large_orders"""),
    Case("What was average revenue per order in 2024 for customers who purchased in both the first half and second half of 2024? Round to cents.",
         """, active AS (SELECT customer_id FROM details WHERE day BETWEEN '2024-01-01' AND '2024-06-30'
         INTERSECT SELECT customer_id FROM details WHERE day BETWEEN '2024-07-01' AND '2024-12-31'),
         order_totals AS (SELECT order_id,SUM(sales) AS amount FROM details JOIN active USING (customer_id)
         WHERE EXTRACT(YEAR FROM day)=2024 GROUP BY order_id) SELECT ROUND(AVG(amount),2) FROM order_totals"""),
    Case("Give region, revenue and completed order count for December 2025.",
         "SELECT region,SUM(sales),COUNT(DISTINCT order_id) FROM details WHERE day BETWEEN '2025-12-01' AND '2025-12-31' GROUP BY region"),
    Case("Return distinct customer segments purchasing from Electronics in Q1 2025.",
         "SELECT segment FROM details WHERE day BETWEEN '2025-01-01' AND '2025-03-31' AND category='Electronics' GROUP BY segment"),
    Case("Which category and customer segment pairs had the highest average selling price per unit in 2025? Return the top three, with category, segment and average selling price rounded to cents.",
         "SELECT category,segment,ROUND(SUM(sales)/SUM(qty),2) FROM details WHERE EXTRACT(YEAR FROM day)=2025 GROUP BY 1,2 ORDER BY SUM(sales)/SUM(qty) DESC LIMIT 3", True),
    Case("What was gross profit margin as a percentage on weekend order lines in Q4 2024? Round to two decimals.",
         "SELECT ROUND(100*SUM(sales-cost)/SUM(sales),2) FROM details WHERE day BETWEEN '2024-10-01' AND '2024-12-31' AND EXTRACT(DOW FROM day) IN (0,6)"),
)
