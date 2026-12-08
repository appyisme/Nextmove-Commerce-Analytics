"""Write deterministic recommendation artefacts from a synthetic database."""

import argparse
import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from nextmove.recommendations import recommend
from nextmove.recommendations.benchmark import write_benchmark

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data/nextmove.db")
    parser.add_argument("--alerts", type=Path, default=ROOT / "data/detected_anomalies.csv")
    parser.add_argument("--truth", type=Path, default=ROOT / "data/anomalies_truth.csv")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "data/scenarios_truth.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "data/recommendations.csv")
    parser.add_argument("--report", type=Path, help="Update the seed-42 and held-out benchmarks.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    alerts = pd.read_csv(args.alerts, parse_dates=["date"])
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = recommend(db, alerts)
        if args.report:
            truth = pd.read_csv(args.truth, parse_dates=["date"])
            scenarios = pd.read_csv(args.scenarios, dtype={"entity": str})
            write_benchmark(records, alerts, truth, scenarios, db, args.report)
    serialised = records.copy()
    for column in ("evidence", "alert_keys"):
        serialised[column] = serialised[column].map(
            lambda rows: json.dumps(rows, ensure_ascii=False, allow_nan=False)
        )
    serialised.to_csv(args.output, index=False, float_format="%.2f", lineterminator="\n")


if __name__ == "__main__":
    main()
