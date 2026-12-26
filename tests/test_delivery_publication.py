import csv
import re
from pathlib import Path

import pytest

from nextmove.delivery_risk.publish import COLUMNS, publication_rows, publish


def test_publish_exports_only_approved_aggregate_grains(tmp_path):
    source = tmp_path / "frozen.csv"
    source.write_text(
        "section,model,group,orders,late,pr_auc,roc_auc,precision,recall,brier,bin,mean_prediction,"
        "observed_rate,order_id,customer_unique_id,seller_id,purchased_at,delivered_at\n"
        "month,XGBoost,2018-06,50,5,0.2,0.7,0.1,0.2,0.1,,,,order-1,buyer-1,seller-1,2018-06-03,2018-06-04\n"
        "state,XGBoost,SP,49,4,0.2,0.7,0.1,0.2,0.1,,,,order-2,buyer-2,seller-2,2018-06-05,2018-06-06\n"
        "calibration,XGBoost,,1,,,,,,,2,0.21,1,order-3,buyer-3,seller-3,2018-06-05,2018-06-06\n"
        "calibration,XGBoost,,50,,,,,,,1,0.145,0.12,,,,,\n"
        "prediction,XGBoost,,1,1,,,,,,,,,order-4,buyer-4,seller-4,2018-06-07,2018-06-08\n",
        encoding="utf-8",
    )
    output = tmp_path / "published.csv"
    publish(source, output)
    with output.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert set(reader.fieldnames) == {
            "section", "model", "orders", "late", "selected", "threshold", "pr_auc", "roc_auc",
            "precision", "recall", "brier", "pr_auc_low", "pr_auc_high", "roc_auc_low", "roc_auc_high",
            "precision_low", "precision_high", "recall_low", "recall_high", "brier_low", "brier_high",
            "bin", "mean_prediction", "observed_rate", "ratio", "tp", "fp", "fn", "illustrative_cost", "group",
        }
        rows = list(reader)
    assert [(row["section"], row["group"], row["orders"]) for row in rows] == [
        ("month", "2018-06", "50"), ("calibration", "", "50"),
    ]
    assert (rows[0]["pr_auc"], rows[1]["mean_prediction"]) == ("0.2", "0.145")
    assert not re.search(r"(order-|buyer-|seller-|\d{4}-\d{2}-\d{2})", output.read_text())


def test_publish_rejects_full_dates_and_duplicate_grains():
    row = {
        "section": "month", "model": "XGBoost", "group": "2018-06", "orders": "50", "late": "2",
        "pr_auc": "0.11", "roc_auc": "0.62", "precision": "0.1", "recall": "0.2", "brier": "0.09",
    }
    with pytest.raises(ValueError, match="group label"):
        list(publication_rows([{**row, "group": "2018-06-01"}]))
    with pytest.raises(ValueError, match="Duplicate aggregate grain"):
        list(publication_rows([row, row]))


def test_shipped_file_contains_only_publishable_aggregates():
    path = Path(__file__).resolve().parents[1] / "data" / "published" / "late_delivery_aggregates.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames) == COLUMNS
        rows = list(reader)
    populated = [{field: value for field, value in row.items() if value} for row in rows]
    projected = [{field: value for field, value in row.items() if value} for row in publication_rows(rows)]
    assert populated == projected
    assert {row["section"] for row in rows} == {"test", "calibration", "tradeoff", "month", "state"}
