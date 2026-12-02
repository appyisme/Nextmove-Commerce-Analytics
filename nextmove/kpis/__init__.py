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
