import csv
import sqlite3
from contextlib import closing

import pytest

from data.generate import generate


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    output = tmp_path_factory.mktemp("synthetic")
    generate(output_dir=output)
    with closing(sqlite3.connect(output / "nextmove.db")) as db:
        yield db, output / "anomalies_truth.csv"


def test_row_counts_and_daily_coverage(dataset):
    db, _ = dataset
    assert db.execute("SELECT COUNT(*) FROM products").fetchone() == (40,)
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (365 * 3,)
    assert db.execute("SELECT COUNT(*) FROM ad_spend").fetchone() == (365 * 4,)
    assert db.execute("SELECT COUNT(*) FROM inventory_snapshots").fetchone() == (53 * 40,)
    assert db.execute("""
        SELECT channel, MIN(order_date), MAX(order_date), COUNT(DISTINCT order_date)
        FROM orders GROUP BY channel ORDER BY channel
    """).fetchall() == [
        (channel, "2025-01-01", "2025-12-31", 365)
        for channel in ("amazon", "flipkart", "website")
    ]
    order_count = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert 55_000 < order_count < 65_000
    assert db.execute("SELECT COUNT(*) FROM fees").fetchone() == (order_count,)
    assert db.execute("SELECT COUNT(DISTINCT order_id) FROM order_items").fetchone() == (
        order_count,
    )


def test_referential_integrity(dataset):
    db, _ = dataset
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_weekly_roas_covers_all_positive_spend(dataset):
    db, _ = dataset
    spend_weeks = db.execute("""
        SELECT sales_channel, strftime('%Y-%W', date), SUM(spend)
        FROM ad_spend GROUP BY 1, 2 HAVING SUM(spend) > 0 ORDER BY 1, 2
    """).fetchall()
    roas_weeks = db.execute("""
        SELECT channel, week, ad_spend FROM v_weekly_roas
        WHERE roas IS NOT NULL AND roas = ROUND(net_revenue / ad_spend, 2)
        ORDER BY 1, 2
    """).fetchall()
    assert len(spend_weeks) == 159
    assert roas_weeks == spend_weeks


def test_anomaly_labels_match_loaded_values(dataset):
    db, labels = dataset
    queries = {
        "orders": "SELECT COUNT(*) FROM orders WHERE order_date = ? AND channel = ?",
        "sessions": "SELECT sessions FROM sessions WHERE date = ? AND channel = ?",
        "ad_spend": "SELECT SUM(spend) FROM ad_spend WHERE date = ? AND sales_channel = ?",
    }
    with labels.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 5
    assert len({(row["date"], row["channel"], row["metric"]) for row in rows}) == 5
    for row in rows:
        observed, = db.execute(queries[row["metric"]], (row["date"], row["channel"])).fetchone()
        assert observed == pytest.approx(float(row["observed"]))
        ratio = observed / float(row["baseline"])
        if row["label"].endswith("_spike"):
            assert ratio >= 3
        else:
            assert row["label"].endswith("_drop")
            assert ratio <= 0.31


def test_cod_has_higher_rto_and_orders_show_seasonality(dataset):
    db, _ = dataset
    rates = dict(db.execute("""
        SELECT payment_mode, AVG(status = 'RTO') FROM orders GROUP BY payment_mode
    """))
    assert 0.24 <= rates["COD"] <= 0.30
    assert 0.01 <= rates["PREPAID"] <= 0.04
    daily = db.execute("""
        SELECT order_date, COUNT(*) FROM orders GROUP BY order_date
    """).fetchall()
    counts = dict(daily)
    festive = sum(counts[f"2025-10-{day:02}"] for day in range(10, 25)) / 15
    regular = sum(count for day, count in daily if not "2025-10-10" <= day <= "2025-10-24") / 350
    assert festive > 1.7 * regular
    weekend, weekday = db.execute("""
        WITH daily AS (
            SELECT strftime('%w', order_date) IN ('0', '6') AS weekend, COUNT(*) AS orders
            FROM orders GROUP BY order_date
        )
        SELECT AVG(CASE WHEN weekend THEN orders END),
               AVG(CASE WHEN NOT weekend THEN orders END)
        FROM daily
    """).fetchone()
    assert weekend > 1.15 * weekday


def test_planted_scenarios_are_present_and_other_channels_stay_profitable(dataset):
    db, labels = dataset
    from nextmove.anomalies import detect_alerts
    from nextmove.kpis import daily_alert_metrics
    from nextmove.recommendations import recommend

    assert db.execute("""
        SELECT COUNT(*) FROM orders
        WHERE pincode IS NULL OR length(pincode) != 6 OR pincode GLOB '*[^0-9]*'
    """).fetchone() == (0,)
    with labels.with_name("scenarios_truth.csv").open(encoding="utf-8", newline="") as file:
        expected = {(row["type"], row["entity"]) for row in csv.DictReader(file)}
    assert expected == {
        ("loss_making_spend", "flipkart"), ("cod_tightening", "911"), ("cod_tightening", "916"),
    }
    recommendations = recommend(db, detect_alerts(daily_alert_metrics(db)))
    actual = {
        (row.type, row.entity)
        for row in recommendations.itertuples(index=False)
        if row.type in {"loss_making_spend", "cod_tightening"}
    }
    assert actual == expected
