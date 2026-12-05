"""Read SQL-defined KPIs into pandas DataFrames."""

from sqlite3 import Connection

import pandas as pd


def daily_net_revenue(db: Connection) -> pd.DataFrame:
    """Return daily delivered-order revenue by sales channel."""
    return pd.read_sql_query(
        "SELECT * FROM v_daily_net_revenue ORDER BY date, channel",
        db,
        parse_dates=["date"],
    )


def channel_profit(db: Connection, start: str, end: str) -> pd.DataFrame:
    """Return profit by channel for an inclusive ISO date range."""
    return pd.read_sql_query("""
        WITH sales AS (
            SELECT r.channel, SUM(r.net_revenue) AS revenue,
                SUM(CASE WHEN r.status = 'DELIVERED' THEN r.cogs ELSE 0 END) AS cogs,
                SUM(COALESCE(f.fees, 0)) AS fees,
                AVG(r.status = 'RTO') AS rto_rate
            FROM v_order_net_revenue r
            LEFT JOIN v_order_fee_totals f USING (order_id)
            WHERE r.order_date BETWEEN :start AND :end
            GROUP BY r.channel
        ), ads AS (
            SELECT sales_channel AS channel, SUM(spend) AS spend
            FROM ad_spend WHERE date BETWEEN :start AND :end GROUP BY sales_channel
        ), channels AS (
            SELECT channel FROM sales UNION SELECT channel FROM ads
        ), totals AS (
            SELECT channels.channel, COALESCE(revenue, 0) AS net_revenue,
                COALESCE(spend, 0) AS ad_spend, COALESCE(cogs, 0) AS cogs,
                COALESCE(fees, 0) AS fees, rto_rate
            FROM channels LEFT JOIN sales USING (channel) LEFT JOIN ads USING (channel)
        )
        SELECT *, CASE WHEN ad_spend > 0 THEN net_revenue / ad_spend END AS roas,
            net_revenue - cogs - fees - ad_spend AS contribution_margin
        FROM totals ORDER BY channel
    """, db, params={"start": start, "end": end})


def daily_alert_metrics(db: Connection) -> pd.DataFrame:
    """Return the daily channel metrics represented in the anomaly labels."""
    return pd.read_sql_query("""
        SELECT order_date AS date, channel, 'orders' AS metric, COUNT(*) AS value
        FROM orders GROUP BY order_date, channel
        UNION ALL
        SELECT date, channel, 'sessions', sessions FROM sessions
        UNION ALL
        SELECT date, sales_channel, 'ad_spend', SUM(spend)
        FROM ad_spend GROUP BY date, sales_channel
        ORDER BY date, channel, metric
    """, db, parse_dates=["date"])


def profit_totals(channels: pd.DataFrame) -> dict:
    """Pool selected channel amounts and calculate blended ROAS."""
    totals = channels[["net_revenue", "ad_spend", "contribution_margin"]].sum().to_dict()
    spend = totals["ad_spend"]
    totals["roas"] = totals["net_revenue"] / spend if spend > 0 else None
    return totals


def weekly_channel_kpis(db: Connection) -> pd.DataFrame:
    """Return weekly orders, delivered revenue, costs and rates by sales channel."""
    return pd.read_sql_query("SELECT * FROM v_weekly_channel_kpis ORDER BY week, channel", db)


def weekly_roas(db: Connection) -> pd.DataFrame:
    """Return weekly blended ROAS and contribution margin by sales channel."""
    return pd.read_sql_query("SELECT * FROM v_weekly_roas ORDER BY week, channel", db)


def return_and_rto_rates(db: Connection) -> pd.DataFrame:
    """Return separate return and RTO rates by sales channel and payment mode."""
    return pd.read_sql_query(
        "SELECT * FROM v_return_and_rto_rates ORDER BY channel, payment_mode", db
    )


def sku_contribution_margin(db: Connection) -> pd.DataFrame:
    """Return contribution after allocated order fees for each SKU with order activity."""
    return pd.read_sql_query("SELECT * FROM v_sku_contribution_margin ORDER BY sku", db)


def inventory_days_of_cover(db: Connection) -> pd.DataFrame:
    """Return days of cover at each SKU snapshot using trailing 28-day delivered demand."""
    return pd.read_sql_query(
        "SELECT * FROM v_inventory_days_of_cover ORDER BY snapshot_date, sku", db
    )
