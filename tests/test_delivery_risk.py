import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nextmove.connectors.olist import FILES, OlistAdapter
from nextmove.delivery_risk.evaluation import (
    choose_threshold,
    chronological_split,
    mature_labels,
    metrics,
)
from nextmove.delivery_risk.features import FEATURES, cohort, feature_frame


def test_target_and_feature_allowlist(tmp_path):
    fixtures = Path(__file__).with_name("fixtures") / "olist"
    files = {name: (fixtures / name).read_bytes() for name in FILES.values()}
    db = tmp_path / "olist.db"
    OlistAdapter().load(files, db)
    labels = cohort(db).set_index("order_id")
    assert set(labels.index) == {"d1", "d2", "d3"}
    assert sorted(labels.late.dropna().tolist()) == [0, 1]
    assert labels.late.isna().sum() == 1
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("""
            UPDATE olist_order_details SET delivered_at = date(estimated_at) || ' 17:00:00'
            WHERE order_id = 'd1'
        """)
        connection.commit()
    assert cohort(db).set_index("order_id").loc["d1", "late"] == 0

    inputs = cohort(db)
    orders = tmp_path / FILES["orders"]
    items = pd.read_csv(fixtures / FILES["order_items"]).assign(seller_id="s1")
    items.to_csv(tmp_path / FILES["order_items"], index=False)
    products = pd.read_csv(fixtures / FILES["products"])
    products.assign(product_weight_g=4, product_length_cm=3, product_height_cm=2, product_width_cm=1).to_csv(
        tmp_path / FILES["products"], index=False
    )
    (tmp_path / "olist_sellers_dataset.csv").write_text(
        "seller_id,seller_state,seller_zip_code_prefix\ns1,SP,01234\n"
    )
    (tmp_path / "olist_geolocation_dataset.csv").write_text(
        "geolocation_zip_code_prefix,geolocation_lat,geolocation_lng\n"
        "01234,-23,-46\n12345,-24,-46\n"
    )
    raw = pd.read_csv(fixtures / FILES["orders"])
    raw["order_approved_at"] = "2025-01-02 12:00:00"
    raw.to_csv(orders, index=False)
    original = feature_frame(db, tmp_path, inputs)
    assert tuple(original.columns) == (*FEATURES, "decision_at")
    assert original.loc["d1", ["price", "freight", "items", "seller_state", "payment_type"]].tolist() == [
        100, 8, 3, "SP", "credit_card",
    ]
    assert original.loc["d1", "distance_km"] == 0
    assert original.loc["d2", "distance_km"] == pytest.approx(111.19, abs=0.01)
    assert original.loc["d1", "decision_at"] == pd.Timestamp("2025-01-02 12:00:00")
    raw.assign(order_delivered_customer_date="2030-01-01", order_status="changed").to_csv(orders, index=False)
    items.assign(shipping_limit_date="2030-01-01").to_csv(tmp_path / FILES["order_items"], index=False)
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("UPDATE olist_reviews SET score = 1")
        connection.execute("UPDATE olist_order_details SET delivered_at = '2030-01-01'")
        connection.commit()
    changed = cohort(db)
    assert changed.loc[changed.order_id.eq("d1"), "late"].item() == 1
    pd.testing.assert_frame_equal(feature_frame(db, tmp_path, changed), original)


def test_chronological_split_and_label_availability():
    purchases = pd.date_range("2025-01-01", periods=10).repeat(2)
    frame = pd.DataFrame({"purchased_at": purchases, "decision_at": purchases + pd.Timedelta(hours=1),
                          "delivered_at": purchases + pd.Timedelta(days=1)})
    (train, validation, test), (validation_start, test_start) = chronological_split(frame.iloc[::-1])
    assert [len(period) for period in (train, validation, test)] == [12, 4, 4]
    assert train.purchased_at.max() < validation_start == validation.purchased_at.min()
    assert validation.purchased_at.max() < test_start == test.purchased_at.min()
    train = train.copy()
    train.loc[0, "decision_at"] = validation_start
    assert len(mature_labels(train, validation_start)) == 9
    assert len(mature_labels(validation, test_start)) == 2


def test_metrics_and_cost_policy_by_hand():
    y = np.array([0, 1, 0, 1])
    p = np.array([0.1, 0.8, 0.4, 0.6])
    assert metrics(y, p, 0.7) == pytest.approx({
        "pr_auc": 1, "roc_auc": 1, "precision": 1, "recall": 0.5, "brier": 0.0925,
    })
    assert choose_threshold(y, p, 1) == 0.6
    p = np.array([0.7, 0.8, 0.4, 0.6])
    assert choose_threshold(y, p, 1) == 0.8
    assert choose_threshold(y, p, 2) == 0.6
    assert choose_threshold([0, 1], [0.4, 0.4], 1) > 1


def _render_risk(path):
    from pathlib import Path

    from app.delivery_risk import delivery_risk_page

    delivery_risk_page(Path(path))


def test_delivery_dashboard_uses_aggregate_results_only(tmp_path):
    from streamlit.testing.v1 import AppTest

    path = tmp_path / "late_delivery_aggregates.csv"
    app = AppTest.from_function(_render_risk, args=(str(path),)).run()
    assert not app.exception
    assert any("results are unavailable" in item.body for item in app.get("html"))

    from app.delivery_risk import METRICS

    test_row = {"section": "test", "model": "Toy", "threshold": 0.3, "selected": True}
    for metric in METRICS:
        test_row.update({metric: 0.4, f"{metric}_low": 0.3, f"{metric}_high": 0.5})
    pd.DataFrame([
        test_row,
        {"section": "calibration", "model": "Toy", "orders": 10, "mean_prediction": 0.21, "observed_rate": 0.2},
        {"section": "tradeoff", "ratio": 2, "threshold": 0.3, "fp": 2, "fn": 1, "illustrative_cost": 20},
    ]).to_csv(path, index=False)
    app.run()
    assert not app.exception
    assert len(app.get("vega_lite_chart")) == 1
    assert any("0.400 [0.300, 0.500]" in item.body for item in app.get("html"))
