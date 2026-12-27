-- NextMove Commerce: unified schema (SQLite)
-- Every connector (Amazon CSV, Flipkart CSV, Shopify, ...) maps into these tables.

CREATE TABLE dataset_metadata (source TEXT PRIMARY KEY, currency TEXT NOT NULL);
INSERT INTO dataset_metadata VALUES ('synthetic', 'INR');

CREATE TABLE products (
    sku        TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    category   TEXT,
    unit_cost  REAL NOT NULL,
    mrp        REAL NOT NULL
);

CREATE TABLE orders (
    order_id     TEXT PRIMARY KEY,
    channel      TEXT NOT NULL,              -- website, amazon, flipkart, ...
    order_date   TEXT NOT NULL,              -- ISO date, YYYY-MM-DD
    payment_mode TEXT NOT NULL CHECK (payment_mode IN ('COD', 'PREPAID')),
    status       TEXT NOT NULL CHECK (status IN ('DELIVERED', 'CANCELLED', 'RTO', 'RETURNED')),
    pincode      TEXT,
    customer_id  TEXT
);

CREATE TABLE order_items (
    order_id      TEXT NOT NULL REFERENCES orders (order_id),
    sku           TEXT NOT NULL REFERENCES products (sku),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    selling_price REAL NOT NULL,             -- per unit, after discounts
    PRIMARY KEY (order_id, sku)
);

CREATE TABLE fees (
    order_id     TEXT PRIMARY KEY REFERENCES orders (order_id),
    commission   REAL NOT NULL DEFAULT 0,
    shipping_fee REAL NOT NULL DEFAULT 0,
    other_fee    REAL NOT NULL DEFAULT 0
);

CREATE TABLE ad_spend (
    date              TEXT NOT NULL,
    ad_platform       TEXT NOT NULL,         -- meta, google, amazon_ads, ...
    sales_channel     TEXT NOT NULL,         -- where the traffic lands
    campaign          TEXT NOT NULL,
    spend             REAL NOT NULL,
    impressions       INTEGER,
    clicks            INTEGER,
    attributed_orders INTEGER,
    PRIMARY KEY (date, ad_platform, campaign)
);

CREATE TABLE sessions (
    date     TEXT NOT NULL,
    channel  TEXT NOT NULL,
    sessions INTEGER NOT NULL,
    PRIMARY KEY (date, channel)
);

CREATE TABLE inventory_snapshots (
    date          TEXT NOT NULL,
    sku           TEXT NOT NULL REFERENCES products (sku),
    units_on_hand INTEGER NOT NULL,
    PRIMARY KEY (date, sku)
);

CREATE VIEW v_order_item_financials AS
SELECT
    oi.order_id,
    oi.sku,
    oi.quantity,
    oi.quantity * oi.selling_price AS gross_revenue,
    oi.quantity * p.unit_cost AS cogs
FROM order_items oi
JOIN products p ON p.sku = oi.sku;

-- Order-level revenue and cost before adjusting for order status.
CREATE VIEW v_order_revenue AS
SELECT
    o.order_id,
    o.channel,
    o.order_date,
    o.payment_mode,
    o.status,
    SUM(oi.gross_revenue) AS gross_revenue,
    SUM(oi.cogs) AS cogs
FROM orders o
JOIN v_order_item_financials oi ON oi.order_id = o.order_id
GROUP BY o.order_id;

CREATE VIEW v_order_net_revenue AS
SELECT *,
    CASE WHEN status = 'DELIVERED' THEN gross_revenue ELSE 0 END AS net_revenue
FROM v_order_revenue;

CREATE VIEW v_daily_net_revenue AS
SELECT order_date AS date, channel, SUM(net_revenue) AS net_revenue
FROM v_order_net_revenue
GROUP BY order_date, channel;

CREATE VIEW v_order_fee_totals AS
SELECT order_id, commission + shipping_fee + other_fee AS fees
FROM fees;

-- Weekly KPIs per channel. Revenue and COGS count delivered orders only;
-- fees are charged on every order, including RTO and returns.
CREATE VIEW v_weekly_channel_kpis AS
SELECT
    r.channel,
    strftime('%Y-%W', r.order_date) AS week,
    COUNT(*) AS orders,
    SUM(CASE WHEN r.status = 'DELIVERED' THEN 1 ELSE 0 END) AS delivered_orders,
    SUM(r.net_revenue) AS net_revenue,
    SUM(CASE WHEN r.status = 'DELIVERED' THEN r.cogs ELSE 0 END) AS cogs,
    SUM(COALESCE(f.fees, 0)) AS fees,
    ROUND(1.0 * SUM(CASE WHEN r.status IN ('RTO', 'RETURNED') THEN 1 ELSE 0 END) / COUNT(*), 4) AS return_rate,
    ROUND(1.0 * SUM(CASE WHEN r.payment_mode = 'COD' THEN 1 ELSE 0 END) / COUNT(*), 4) AS cod_share
FROM v_order_net_revenue r
LEFT JOIN v_order_fee_totals f ON f.order_id = r.order_id
GROUP BY r.channel, week;

-- Blended weekly ROAS: net revenue on a channel divided by ad spend landing on it.
CREATE VIEW v_weekly_roas AS
WITH weekly_spend AS (
    SELECT sales_channel AS channel, strftime('%Y-%W', date) AS week, SUM(spend) AS spend
    FROM ad_spend
    GROUP BY sales_channel, week
), channel_weeks AS (
    SELECT channel, week FROM v_weekly_channel_kpis
    UNION
    SELECT channel, week FROM weekly_spend
)
SELECT
    w.channel,
    w.week,
    COALESCE(k.net_revenue, 0) AS net_revenue,
    COALESCE(a.spend, 0) AS ad_spend,
    CASE WHEN a.spend > 0 THEN ROUND(COALESCE(k.net_revenue, 0) / a.spend, 2) END AS roas,
    COALESCE(k.net_revenue - k.cogs - k.fees, 0) - COALESCE(a.spend, 0) AS contribution_margin
FROM channel_weeks w
LEFT JOIN v_weekly_channel_kpis k ON k.channel = w.channel AND k.week = w.week
LEFT JOIN weekly_spend a ON a.channel = w.channel AND a.week = w.week;

-- Separate final outcomes, both as a share of placed orders.
CREATE VIEW v_return_and_rto_rates AS
SELECT
    channel,
    payment_mode,
    COUNT(*) AS orders,
    SUM(status = 'RETURNED') AS returned_orders,
    SUM(status = 'RTO') AS rto_orders,
    ROUND(AVG(status = 'RETURNED'), 4) AS return_rate,
    ROUND(AVG(status = 'RTO'), 4) AS rto_rate
FROM orders
GROUP BY channel, payment_mode;

-- Allocate each order's fees by item value, using units for zero-value orders.
CREATE VIEW v_sku_order_contribution AS
WITH basket_lines AS (
    SELECT *,
        SUM(gross_revenue) OVER (PARTITION BY order_id) AS basket_value,
        SUM(quantity) OVER (PARTITION BY order_id) AS basket_units
    FROM v_order_item_financials
)
SELECT
    b.sku,
    o.order_date,
    o.status = 'DELIVERED' AS delivered,
    CASE WHEN o.status = 'DELIVERED' THEN b.gross_revenue ELSE 0 END AS net_revenue,
    CASE WHEN o.status = 'DELIVERED' THEN b.cogs ELSE 0 END AS cogs,
    COALESCE(f.fees, 0) * CASE
        WHEN b.basket_value = 0 THEN 1.0 * b.quantity / b.basket_units
        ELSE 1.0 * b.gross_revenue / b.basket_value
    END AS allocated_fees
FROM basket_lines b
JOIN orders o ON o.order_id = b.order_id
LEFT JOIN v_order_fee_totals f ON f.order_id = b.order_id;

CREATE VIEW v_sku_contribution_margin AS
WITH sku_totals AS (
    SELECT sku, SUM(net_revenue) AS net_revenue, SUM(cogs) AS cogs,
        SUM(allocated_fees) AS allocated_fees
    FROM v_sku_order_contribution GROUP BY sku
)
SELECT sku, net_revenue, cogs, allocated_fees,
    net_revenue - cogs - allocated_fees AS contribution_margin
FROM sku_totals;

CREATE VIEW v_weekly_sku_contribution AS
SELECT sku, strftime('%Y-%W', order_date) AS week,
    SUM(delivered) AS orders, SUM(net_revenue - cogs - allocated_fees) AS contribution_margin
FROM v_sku_order_contribution
GROUP BY sku, week;

-- Allocate each channel-day's ad spend evenly across all placed orders.
CREATE VIEW v_weekly_cod_clusters AS
WITH orders_per_day AS (
    SELECT order_date, channel, COUNT(*) AS orders
    FROM orders GROUP BY order_date, channel
), ad_per_day AS (
    SELECT date, sales_channel AS channel, SUM(spend) AS spend
    FROM ad_spend GROUP BY date, sales_channel
), cod AS (
    SELECT o.order_id, o.status, o.channel, o.order_date,
        strftime('%Y-%W', o.order_date) AS week,
        CASE WHEN substr(o.pincode, 1, 3) GLOB '[0-9][0-9][0-9]'
            THEN substr(o.pincode, 1, 3) END AS cluster
    FROM orders o WHERE o.payment_mode = 'COD'
), overall AS (
    SELECT week, AVG(status = 'RTO') AS overall_rto_rate FROM cod GROUP BY week
)
SELECT c.cluster, c.week, COUNT(*) AS orders, AVG(c.status = 'RTO') AS rto_rate,
    overall.overall_rto_rate,
    AVG(CASE WHEN c.status = 'RTO' THEN f.shipping_fee END) AS avg_rto_shipping,
    AVG(CASE WHEN c.status = 'RTO' THEN a.spend / d.orders END) AS avg_rto_ad,
    SUM(c.status = 'RTO') AS rto_orders,
    COUNT(CASE WHEN c.status = 'RTO' AND f.order_id IS NOT NULL
        AND a.spend IS NOT NULL THEN 1 END) AS costed_rto_orders
FROM cod c
JOIN overall USING (week)
JOIN orders_per_day d USING (order_date, channel)
LEFT JOIN ad_per_day a ON a.date = c.order_date AND a.channel = c.channel
LEFT JOIN fees f ON f.order_id = c.order_id
WHERE c.cluster IS NOT NULL
GROUP BY c.cluster, c.week;

-- Snapshots are end-of-day, so the trailing 28 days include the snapshot date.
CREATE VIEW v_inventory_days_of_cover AS
WITH daily_units AS (
    SELECT oi.sku, o.order_date, SUM(oi.quantity) AS delivered_units
    FROM orders o
    JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status = 'DELIVERED'
    GROUP BY oi.sku, o.order_date
), snapshot_demand AS (
    SELECT
        s.date AS snapshot_date,
        s.sku,
        s.units_on_hand,
        COALESCE(SUM(d.delivered_units), 0) / 28.0 AS avg_daily_delivered_units
    FROM inventory_snapshots s
    LEFT JOIN daily_units d
        ON d.sku = s.sku AND d.order_date BETWEEN date(s.date, '-27 days') AND s.date
    GROUP BY s.date, s.sku, s.units_on_hand
)
SELECT snapshot_date, sku, units_on_hand, avg_daily_delivered_units,
    units_on_hand / NULLIF(avg_daily_delivered_units, 0) AS days_of_cover
FROM snapshot_demand;
