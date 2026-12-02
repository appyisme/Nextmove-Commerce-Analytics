-- NextMove Commerce: unified schema (SQLite)
-- Every connector (Amazon CSV, Flipkart CSV, Shopify, ...) maps into these tables.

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

-- Order-level revenue and cost.
CREATE VIEW v_order_revenue AS
SELECT
    o.order_id,
    o.channel,
    o.order_date,
    o.payment_mode,
    o.status,
    SUM(oi.quantity * oi.selling_price) AS gross_revenue,
    SUM(oi.quantity * p.unit_cost)      AS cogs
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p     ON p.sku = oi.sku
GROUP BY o.order_id;

-- Weekly KPIs per channel. Revenue and COGS count delivered orders only;
-- fees are charged on every order, including RTO and returns.
CREATE VIEW v_weekly_channel_kpis AS
SELECT
    r.channel,
    strftime('%Y-%W', r.order_date) AS week,
    COUNT(*) AS orders,
    SUM(CASE WHEN r.status = 'DELIVERED' THEN 1 ELSE 0 END) AS delivered_orders,
    SUM(CASE WHEN r.status = 'DELIVERED' THEN r.gross_revenue ELSE 0 END) AS net_revenue,
    SUM(CASE WHEN r.status = 'DELIVERED' THEN r.cogs ELSE 0 END) AS cogs,
    SUM(COALESCE(f.commission, 0) + COALESCE(f.shipping_fee, 0) + COALESCE(f.other_fee, 0)) AS fees,
    ROUND(1.0 * SUM(CASE WHEN r.status IN ('RTO', 'RETURNED') THEN 1 ELSE 0 END) / COUNT(*), 4) AS return_rate,
    ROUND(1.0 * SUM(CASE WHEN r.payment_mode = 'COD' THEN 1 ELSE 0 END) / COUNT(*), 4) AS cod_share
FROM v_order_revenue r
LEFT JOIN fees f ON f.order_id = r.order_id
GROUP BY r.channel, week;

-- Blended weekly ROAS: net revenue on a channel divided by ad spend landing on it.
CREATE VIEW v_weekly_roas AS
SELECT
    k.channel,
    k.week,
    k.net_revenue,
    COALESCE(a.spend, 0) AS ad_spend,
    CASE WHEN a.spend > 0 THEN ROUND(k.net_revenue / a.spend, 2) END AS roas,
    k.net_revenue - k.cogs - k.fees - COALESCE(a.spend, 0) AS contribution_margin
FROM v_weekly_channel_kpis k
LEFT JOIN (
    SELECT sales_channel AS channel,
           strftime('%Y-%W', date) AS week,
           SUM(spend) AS spend
    FROM ad_spend
    GROUP BY sales_channel, week
) a ON a.channel = k.channel AND a.week = k.week;
