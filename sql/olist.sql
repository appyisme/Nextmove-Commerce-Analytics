-- Olist uses the unified names and keys, with nullable fields for unknown values.
CREATE TABLE dataset_metadata (source TEXT PRIMARY KEY, currency TEXT NOT NULL);
INSERT INTO dataset_metadata VALUES ('olist', 'BRL');

CREATE TABLE products (
    sku TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, unit_cost REAL, mrp REAL
);
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY, channel TEXT NOT NULL, order_date TEXT NOT NULL,
    payment_mode TEXT CHECK (payment_mode IN ('COD', 'PREPAID')),
    status TEXT NOT NULL CHECK (status IN ('DELIVERED', 'CANCELLED', 'RTO', 'RETURNED')),
    pincode TEXT, customer_id TEXT
);
CREATE TABLE order_items (
    order_id TEXT NOT NULL REFERENCES orders, sku TEXT NOT NULL REFERENCES products,
    quantity INTEGER NOT NULL CHECK (quantity > 0), selling_price REAL NOT NULL,
    PRIMARY KEY (order_id, sku)
);
CREATE TABLE fees (
    order_id TEXT PRIMARY KEY REFERENCES orders, commission REAL, shipping_fee REAL, other_fee REAL
);
CREATE TABLE ad_spend (
    date TEXT NOT NULL, ad_platform TEXT NOT NULL, sales_channel TEXT NOT NULL, campaign TEXT NOT NULL,
    spend REAL NOT NULL, impressions INTEGER, clicks INTEGER, attributed_orders INTEGER,
    PRIMARY KEY (date, ad_platform, campaign)
);
CREATE TABLE sessions (
    date TEXT NOT NULL, channel TEXT NOT NULL, sessions INTEGER NOT NULL, PRIMARY KEY (date, channel)
);
CREATE TABLE inventory_snapshots (
    date TEXT NOT NULL, sku TEXT NOT NULL REFERENCES products, units_on_hand INTEGER NOT NULL,
    PRIMARY KEY (date, sku)
);
CREATE TABLE olist_customers (
    customer_id TEXT PRIMARY KEY, customer_unique_id TEXT NOT NULL,
    zip_prefix TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE olist_order_details (
    order_id TEXT PRIMARY KEY REFERENCES orders,
    customer_id TEXT NOT NULL REFERENCES olist_customers,
    purchased_at TEXT NOT NULL, delivered_at TEXT, estimated_at TEXT
);
CREATE TABLE olist_payments (
    order_id TEXT NOT NULL REFERENCES orders, sequence INTEGER NOT NULL,
    payment_type TEXT NOT NULL, payment_value REAL NOT NULL,
    PRIMARY KEY (order_id, sequence)
);
CREATE TABLE olist_reviews (
    order_id TEXT NOT NULL REFERENCES orders, review_id TEXT NOT NULL,
    score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    PRIMARY KEY (order_id, review_id)
);

CREATE VIEW v_olist_order_metrics AS
WITH basket AS (
    SELECT order_id, SUM(quantity * selling_price) AS revenue
    FROM order_items GROUP BY order_id
)
SELECT o.order_id, o.status, o.customer_id, c.state,
    CASE WHEN o.status = 'DELIVERED' THEN b.revenue ELSE 0 END AS net_revenue,
    CASE WHEN o.status = 'DELIVERED' AND d.delivered_at >= d.purchased_at
         THEN julianday(d.delivered_at) - julianday(d.purchased_at) END AS delivery_days,
    CASE WHEN o.status = 'DELIVERED' AND d.delivered_at >= d.purchased_at
              AND date(d.estimated_at) >= date(d.purchased_at)
         THEN date(d.delivered_at) > date(d.estimated_at) END AS late
FROM orders o
JOIN olist_order_details d USING (order_id)
JOIN olist_customers c ON c.customer_id = d.customer_id
LEFT JOIN basket b USING (order_id);

CREATE VIEW v_olist_kpis AS
WITH buyers AS (
    SELECT customer_id, COUNT(*) AS purchases FROM v_olist_order_metrics
    WHERE status = 'DELIVERED' GROUP BY customer_id
)
SELECT COUNT(*) AS orders, ROUND(SUM(net_revenue), 2) AS net_revenue,
    ROUND(AVG(CASE WHEN status = 'DELIVERED' THEN net_revenue END), 2) AS aov,
    AVG(status = 'CANCELLED') AS cancellation_rate, AVG(delivery_days) AS delivery_days,
    AVG(late) AS late_delivery_rate, COUNT(late) AS late_delivery_sample,
    (SELECT AVG(purchases > 1) FROM buyers) AS repeat_purchase_rate,
    CAST(NULL AS REAL) AS roas, CAST(NULL AS REAL) AS contribution_margin
FROM v_olist_order_metrics;

CREATE VIEW v_olist_reviews AS
SELECT score, COUNT(*) AS reviews FROM olist_reviews GROUP BY score;

CREATE VIEW v_olist_category_revenue AS
SELECT COALESCE(p.category, 'Uncategorised') AS category,
    ROUND(SUM(i.quantity * i.selling_price), 2) AS net_revenue
FROM order_items i JOIN products p USING (sku) JOIN orders o USING (order_id)
WHERE o.status = 'DELIVERED' GROUP BY 1;

CREATE VIEW v_olist_state_revenue AS
SELECT state, ROUND(SUM(net_revenue), 2) AS net_revenue
FROM v_olist_order_metrics WHERE status = 'DELIVERED' GROUP BY state;
