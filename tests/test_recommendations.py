import json
import sqlite3
from contextlib import closing
from math import log1p
from pathlib import Path

import pandas as pd
import pytest

from nextmove.recommendations import _alerts, _budget, _cod, _losses, _rank, _restocks
from nextmove.recommendations.config import Config

CFG = Config(lookback_weeks=3, min_orders=12)
WINDOW = "2025-01-06 to 2025-01-26"


def test_loss_requires_healthy_roas_and_loss_and_sample(caplog):
    weeks = pd.DataFrame({
        "channel": "website", "orders": [4, 4, 4], "contribution_margin": [-10, -20, -30],
    })
    totals = pd.DataFrame({"roas": [4], "contribution_margin": [-60]}, index=["website"])
    row, = _losses(weeks, totals, WINDOW, CFG)
    assert [row[f"impact_{key}"] for key in ("low", "base", "high")] == [40, 80, 120]
    assert not list(_losses(weeks, totals.assign(roas=3), WINDOW, CFG))
    assert not list(_losses(weeks, totals.assign(contribution_margin=1), WINDOW, CFG))
    with caplog.at_level("INFO"):
        assert not list(_losses(weeks.iloc[:2], totals, WINDOW, CFG))
    assert "minimum 3 weeks and 12 orders" in caplog.text
    assert not list(_losses(weeks.assign(orders=3), totals, WINDOW, CFG))


def test_restock_projects_only_the_expected_stockout_days():
    weeks = pd.DataFrame({
        "sku": "SKU", "orders": [4, 4, 4], "contribution_margin": [70, 140, 210],
    })
    stock = pd.DataFrame({"snapshot_date": ["2025-01-24"], "days_of_cover": [5]}, index=["SKU"])
    as_of = pd.Timestamp("2025-01-26")
    row, = _restocks(weeks, stock, as_of, WINDOW, CFG)
    assert [row[f"impact_{key}"] for key in ("low", "base", "high")] == [250, 500, 750]
    assert not list(_restocks(weeks, stock.assign(days_of_cover=9), as_of, WINDOW, CFG))
    assert not list(_restocks(weeks.assign(orders=0), stock, as_of, WINDOW, CFG))
    assert not list(_restocks(weeks, stock.assign(snapshot_date="2025-01-01"),
                              as_of, WINDOW, CFG))


def test_cod_cost_uses_shipping_and_allocated_ads_and_excess_rate():
    weeks = pd.DataFrame({
        "cluster": "123", "orders": [4, 4, 4], "rto_rate": [0.5, 0.75, 1.0],
        "overall_rto_rate": 0.25, "avg_rto_shipping": 80, "avg_rto_ad": 20,
        "rto_orders": [2, 3, 4], "costed_rto_orders": [2, 3, 4],
    })
    row, = _cod(weeks, WINDOW, CFG)
    assert [row[f"impact_{key}"] for key in ("low", "base", "high")] == [400, 800, 1200]
    assert not list(_cod(weeks.assign(rto_rate=0.30), WINDOW, CFG))
    assert not list(_cod(weeks.assign(costed_rto_orders=1), WINDOW, CFG))
    assert not list(_cod(weeks.assign(orders=3), WINDOW, CFG))


def test_cod_sql_counts_unlocated_orders_in_overall_rate_and_spreads_ads():
    schema = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(schema.read_text(encoding="utf-8"))
        db.executescript("""
            INSERT INTO orders VALUES
              ('a', 'website', '2025-01-06', 'COD', 'RTO', '012345', NULL),
              ('b', 'website', '2025-01-06', 'COD', 'DELIVERED', '012999', NULL),
              ('c', 'website', '2025-01-06', 'COD', 'DELIVERED', NULL, NULL),
              ('d', 'website', '2025-01-06', 'PREPAID', 'DELIVERED', '012345', NULL);
            INSERT INTO fees VALUES ('a', 0, 80, 0);
            INSERT INTO ad_spend VALUES ('2025-01-06', 'meta', 'website', 'synthetic',
                                         120, NULL, NULL, NULL);
        """)
        row = pd.read_sql_query("SELECT * FROM v_weekly_cod_clusters", db).iloc[0]
    assert row.cluster == "012"
    assert row.orders == 2
    assert row.rto_rate == 0.5
    assert row.overall_rto_rate == pytest.approx(1 / 3)
    assert row.avg_rto_shipping == 80
    assert row.avg_rto_ad == 30


def test_budget_evaluates_same_transfer_at_multiple_in_range_anchors():
    rows = []
    for channel, slope in [("website", 10), ("amazon", 1_000)]:
        for week, spend in enumerate([50, 90, 100, 110, 150]):
            revenue = 500 + slope * log1p(spend / 100)
            rows.append((channel, str(week), spend, revenue, revenue - spend, 4))
    history = pd.DataFrame(rows, columns=[
        "channel", "week", "ad_spend", "net_revenue", "contribution_margin", "orders",
    ])
    recent = history.loc[history.week.isin(["1", "2", "3"])]
    row, = _budget(history, recent, WINDOW, CFG)
    values = sorted(4 * (1_000 * log1p(10 / (100 + spend))
                         + 10 * log1p(-10 / (100 + spend))) for spend in [90, 100, 110])
    assert row["entity"] == "website"
    assert [row[f"impact_{key}"] for key in ("low", "base", "high")] == [
        round(value, 2) for value in values
    ]
    assert not list(_budget(recent, recent, WINDOW, CFG))
    assert not list(_budget(history, recent.assign(orders=3), WINDOW, CFG))


def test_alerts_require_recency_and_prior_orders_and_have_no_money():
    weekly = pd.DataFrame({
        "channel": "website", "week": ["2025-01", "2025-02", "2025-03"], "orders": 4,
    })
    alerts = pd.DataFrame({
        "date": pd.to_datetime(["2025-01-27", "2024-10-01", "2025-02-10"]),
        "channel": "website", "metric": "sessions", "observed": 150, "expected": 50, "z_score": 5,
    })
    as_of = pd.Timestamp("2025-02-01")
    row, = _alerts(alerts, weekly, as_of, CFG)
    assert row["id"] == "anomaly_follow_up:website:sessions:2025-01-27"
    assert all(row[f"impact_{key}"] is None for key in ("low", "base", "high"))
    assert not list(_alerts(alerts, weekly.assign(orders=3), as_of, CFG))


def test_incident_merges_same_channel_and_direction_across_metrics():
    weekly = pd.DataFrame({
        "channel": "website", "week": ["2025-01", "2025-02", "2025-03", "2025-04"],
        "orders": 4,
    })
    alerts = pd.DataFrame({
        "date": pd.to_datetime(["2025-01-27", "2025-01-29", "2025-01-30"]),
        "channel": "website", "metric": ["orders", "sessions", "sessions"],
        "observed": [150, 200, 5], "expected": 50, "z_score": [5, 8, -6],
    })
    rising, falling = _alerts(alerts, weekly, pd.Timestamp("2025-02-01"), CFG)
    assert rising["alert_keys"] == ["website:orders:2025-01-27", "website:sessions:2025-01-29"]
    assert rising["evidence"][0]["value"] == 200
    assert falling["alert_keys"] == ["website:sessions:2025-01-30"]


def test_rank_keeps_strongest_overlap_and_is_deterministic():
    records = [
        {"id": "budget", "type": "budget_shift", "entity": "website", "_destination": "amazon",
         "impact_low": 15, "impact_base": 25, "impact_high": 30, "confidence": "low",
         "evidence": [{"metric": "transfer"}]},
        {"id": "loss", "type": "loss_making_spend", "entity": "amazon",
         "impact_low": 10, "impact_base": 20, "impact_high": 30, "confidence": "medium",
         "evidence": [{"metric": "contribution"}]},
        {"id": "restock", "type": "restock_risk", "entity": "SKU",
         "impact_low": 10, "impact_base": 25, "impact_high": 35, "confidence": "medium",
         "evidence": [{"metric": "stock"}]},
    ]
    result = _rank(records)
    assert result.id.tolist() == ["restock", "budget"]
    assert result.evidence.map(bool).all()
    assert (result.impact_low <= result.impact_base).all()
    assert (result.impact_base <= result.impact_high).all()
    pd.testing.assert_frame_equal(result, _rank(reversed(records)))


def test_published_recommendations_have_traceable_evidence_and_ordered_ranges():
    path = Path(__file__).resolve().parents[1] / "data" / "recommendations.csv"
    records = pd.read_csv(path)
    assert not records.empty
    assert records.id.is_unique
    assert records.priority_rank.tolist() == list(range(1, len(records) + 1))
    for cell in records.evidence:
        evidence = json.loads(cell)
        assert evidence
        for item in evidence:
            assert item["metric"] and item["time_window"] and item["source"]
            assert isinstance(item["value"], (float, int))
    priced = records.loc[records.impact_base.notna()]
    assert not priced.empty
    assert priced.impact_base.is_monotonic_decreasing
    assert (priced.impact_low <= priced.impact_base).all()
    assert (priced.impact_base <= priced.impact_high).all()
    assert records.loc[records.type == "anomaly_follow_up",
                       ["impact_low", "impact_base", "impact_high"]].isna().all().all()
