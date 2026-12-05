import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest

from nextmove.kpis import (
    channel_profit,
    inventory_days_of_cover,
    profit_totals,
    return_and_rto_rates,
    sku_contribution_margin,
    weekly_channel_kpis,
    weekly_roas,
)


def test_channel_profit_uses_exact_dates_and_blended_roas(db):
    profit = channel_profit(db, "2025-01-29", "2025-01-29").set_index("channel")
    assert profit.loc["website", ["net_revenue", "cogs", "fees", "rto_rate"]].tolist() == [
        250, 100, 47, 0.25,
    ]
    assert pd.isna(profit.loc["website", "roas"])
    assert profit.loc["amazon", "contribution_margin"] == -40
    assert profit_totals(profit) == {
        "net_revenue": 250, "ad_spend": 40, "contribution_margin": 63, "roas": 6.25,
    }

SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA.read_text(encoding="utf-8"))
        connection.executescript("""
            INSERT INTO products VALUES
                ('A', 'Synthetic A', NULL, 30, 100),
                ('B', 'Synthetic B', NULL, 40, 50),
                ('C', 'Synthetic C', NULL, 20, 80);
            INSERT INTO orders (order_id, channel, order_date, payment_mode, status) VALUES
                ('sale', 'website', '2025-01-29', 'COD', 'DELIVERED'),
                ('return', 'website', '2025-01-29', 'PREPAID', 'RETURNED'),
                ('rto', 'website', '2025-01-29', 'COD', 'RTO'),
                ('cancel', 'website', '2025-01-29', 'PREPAID', 'CANCELLED'),
                ('outside', 'amazon', '2025-01-01', 'PREPAID', 'DELIVERED'),
                ('boundary', 'amazon', '2025-01-02', 'PREPAID', 'DELIVERED'),
                ('future', 'flipkart', '2025-01-30', 'COD', 'DELIVERED');
            INSERT INTO order_items VALUES
                ('sale', 'A', 2, 100), ('sale', 'B', 1, 50),
                ('return', 'A', 1, 100), ('rto', 'B', 1, 50),
                ('cancel', 'A', 1, 0), ('cancel', 'B', 3, 0),
                ('outside', 'A', 7, 100), ('boundary', 'A', 3, 100),
                ('future', 'A', 4, 100);
            INSERT INTO fees VALUES
                ('sale', 10, 10, 5), ('return', 0, 8, 0),
                ('rto', 0, 6, 0), ('cancel', 0, 0, 8);
            INSERT INTO ad_spend (date, ad_platform, sales_channel, campaign, spend) VALUES
                ('2025-01-27', 'meta', 'website', 'synthetic-meta', 30),
                ('2025-02-02', 'google', 'website', 'synthetic-search', 20),
                ('2025-01-29', 'amazon_ads', 'amazon', 'synthetic-amazon', 40);
            INSERT INTO inventory_snapshots VALUES
                ('2025-01-29', 'A', 20), ('2025-01-29', 'B', 0), ('2025-01-29', 'C', 15);
        """)
        yield connection


def test_weekly_channel_kpis(db):
    frame = weekly_channel_kpis(db).set_index(["week", "channel"])
    assert frame.loc[("2025-04", "website")].to_dict() == {
        "orders": 4,
        "delivered_orders": 1,
        "net_revenue": 250,
        "cogs": 100,
        "fees": 47,
        "return_rate": 0.5,
        "cod_share": 0.5,
    }


def test_weekly_roas_and_contribution_margin(db):
    frame = weekly_roas(db).set_index(["week", "channel"])
    assert frame.loc[("2025-04", "website")].to_dict() == {
        "net_revenue": 250, "ad_spend": 50, "roas": 5, "contribution_margin": 53,
    }
    assert frame.loc[("2025-04", "amazon")].to_dict() == {
        "net_revenue": 0, "ad_spend": 40, "roas": 0, "contribution_margin": -40,
    }
    assert pd.isna(frame.loc[("2025-00", "amazon"), "roas"])
    assert frame.loc[("2025-00", "amazon"), "contribution_margin"] == 700


def test_return_and_rto_rates(db):
    frame = return_and_rto_rates(db).set_index(["channel", "payment_mode"])
    assert frame.loc[("website", "COD")].to_dict() == {
        "orders": 2, "returned_orders": 0, "rto_orders": 1, "return_rate": 0, "rto_rate": 0.5,
    }
    assert frame.loc[("website", "PREPAID")].to_dict() == {
        "orders": 2, "returned_orders": 1, "rto_orders": 0, "return_rate": 0.5, "rto_rate": 0,
    }
    assert frame.loc[("amazon", "PREPAID"), "return_rate"] == 0


def test_sku_contribution_margin_allocates_all_order_fees(db):
    frame = sku_contribution_margin(db).set_index("sku")
    assert frame.loc["A"].to_dict() == {
        "net_revenue": 1600, "cogs": 480, "allocated_fees": 30, "contribution_margin": 1090,
    }
    assert frame.loc["B"].to_dict() == {
        "net_revenue": 50, "cogs": 40, "allocated_fees": 17, "contribution_margin": -7,
    }
    assert frame["allocated_fees"].sum() == 47


def test_inventory_days_of_cover_uses_trailing_delivered_units(db):
    frame = inventory_days_of_cover(db).set_index(["snapshot_date", "sku"])
    assert frame.loc[("2025-01-29", "A")].to_dict() == pytest.approx({
        "units_on_hand": 20, "avg_daily_delivered_units": 5 / 28, "days_of_cover": 112,
    })
    assert frame.loc[("2025-01-29", "B"), "days_of_cover"] == 0
    assert frame.loc[("2025-01-29", "C"), "avg_daily_delivered_units"] == 0
    assert pd.isna(frame.loc[("2025-01-29", "C"), "days_of_cover"])
