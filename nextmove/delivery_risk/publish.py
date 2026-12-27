"""Publish a fixed set of aggregates from saved delivery-risk results."""

import argparse
import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

METRICS = ("pr_auc", "roc_auc", "precision", "recall", "brier")
INTERVALS = tuple(f"{metric}_{bound}" for metric in METRICS for bound in ("low", "high"))
MODELS = {"Naive", "Promised window", "Logistic regression", "XGBoost"}
FIELDS = {
    "test": ("model", "orders", "late", "selected", "threshold", *METRICS, *INTERVALS),
    "calibration": ("model", "bin", "orders", "mean_prediction", "observed_rate"),
    "tradeoff": ("model", "ratio", "threshold", "tp", "fp", "fn", "illustrative_cost"),
    "month": ("model", "group", "orders", "late", *METRICS),
    "state": ("model", "group", "orders", "late", *METRICS),
}
COLUMNS = ("section", *dict.fromkeys(field for fields in FIELDS.values() for field in fields))
KEY = {"test": None, "calibration": "bin", "tradeoff": "ratio", "month": "group", "state": "group"}
MIN_GROUP_ORDERS = 50
GROUP_PATTERN = {"month": r"[0-9]{4}-(0[1-9]|1[0-2])", "state": r"[A-Z]{2}"}
PUBLISHED_PATH = Path("published/late_delivery_aggregates.csv")


def _number(value):
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("Invalid numeric aggregate") from error
    if not result.is_finite() or result < 0:
        raise ValueError("Invalid numeric aggregate")
    return result


def publication_rows(source):
    """Keep one row per aggregate key and suppress small groups and bins."""
    seen = set()
    for row in source:
        section = row["section"]
        if section not in FIELDS:
            continue
        record = {field: row[field] for field in FIELDS[section]}
        if record["model"] not in MODELS:
            raise ValueError("Invalid aggregate model label")
        if section in GROUP_PATTERN and not re.fullmatch(GROUP_PATTERN[section], record["group"]):
            raise ValueError("Invalid aggregate group label")
        if "selected" in record and record["selected"] not in {"True", "False"}:
            raise ValueError("Invalid selection flag")
        numbers = {
            field: _number(value) for field, value in record.items()
            if field not in {"model", "selected", "group"} and (value or field not in METRICS)
        }
        for field in {"orders", "late", "tp", "fp", "fn", "bin"} & numbers.keys():
            if numbers[field] != numbers[field].to_integral_value():
                raise ValueError("Invalid aggregate count or bin")
        if section == "calibration" and numbers["bin"] > 9:
            raise ValueError("Invalid probability bin")
        if "orders" in numbers and numbers["orders"] < MIN_GROUP_ORDERS:
            continue
        dimension = KEY[section]
        key = section, record["model"], numbers.get(dimension, record.get(dimension))
        if key in seen:
            raise ValueError("Duplicate aggregate grain")
        seen.add(key)
        yield {"section": section, **record}


def publish(source_path, output_path):
    with source_path.open(encoding="utf-8", newline="") as source:
        rows = list(publication_rows(csv.DictReader(source)))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/late_delivery_results.csv"))
    parser.add_argument("--output", type=Path, default=Path("data") / PUBLISHED_PATH)
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("The publication needs a separate output file.")
    publish(args.source, args.output)


if __name__ == "__main__":
    main()
