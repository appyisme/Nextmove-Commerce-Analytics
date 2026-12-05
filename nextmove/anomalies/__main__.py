"""Precompute daily seasonal residual alerts for the dashboard."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from nextmove.anomalies import detect_alerts
from nextmove.kpis import daily_alert_metrics

DATA = Path(__file__).resolve().parents[2] / "data"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATA / "nextmove.db")
    parser.add_argument("--output", type=Path, default=DATA / "detected_anomalies.csv")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        alerts = detect_alerts(daily_alert_metrics(db))
    alerts.to_csv(args.output, index=False, float_format="%.6f")


if __name__ == "__main__":
    main()
