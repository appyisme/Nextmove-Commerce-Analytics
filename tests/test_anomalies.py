import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pandas as pd

from nextmove.anomalies import alert_comparison, detect_alerts, score_alert_metrics
from nextmove.anomalies.__main__ import main


def test_festive_history_does_not_inflate_normal_weekday_expectation():
    dates = pd.date_range("2025-08-01", "2025-11-19")
    metrics = pd.DataFrame({
        "date": dates, "channel": "amazon", "metric": "sessions", "value": 100,
    })
    metrics.loc[metrics.date.between("2025-10-10", "2025-10-24"), "value"] = 250
    revised = score_alert_metrics(metrics)
    legacy = score_alert_metrics(metrics, exclude_festive_history=False, version="v1")
    target = pd.Timestamp("2025-10-29")
    assert revised.loc[revised.date == target, "expected"].item() == 100
    assert legacy.loc[legacy.date == target, "expected"].item() == 175


def test_detector_cli_uses_explicit_calendar_without_truth_files(tmp_path, monkeypatch):
    database = tmp_path / "nextmove.db"
    calendar = tmp_path / "promo_calendar.csv"
    output = tmp_path / "detected.csv"
    calendar.write_text("start_date,end_date,expected_multiplier\n2025-06-16,2025-06-27,2.38\n",
                        encoding="utf-8")
    schema = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"
    dates = pd.date_range("2025-04-01", "2025-07-07")
    promotion = dates.to_series().between("2025-06-16", "2025-06-27")
    values = [240 if active else 100 + index % 3 for index, active in enumerate(promotion)]
    values[dates.get_loc("2025-06-27")] = 380
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript(schema.read_text(encoding="utf-8"))
        db.executemany("INSERT INTO sessions VALUES (?, 'amazon', ?)", [
            (day.date().isoformat(), value) for day, value in zip(dates, values, strict=True)
        ])

    opened_inputs = []
    original_open = Path.open

    def record_open(path, mode="r", *args, **kwargs):
        if mode.startswith("r"):
            opened_inputs.append(path)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", record_open)
    monkeypatch.setattr(sys, "argv", [
        "anomalies", "--db", str(database), "--promo-calendar", str(calendar),
        "--output", str(output),
    ])
    main()
    assert opened_inputs == [calendar]
    detected = pd.read_csv(output)
    assert detected.date.tolist() == ["2025-06-27"]
    assert detected.loc[detected.date == "2025-06-27", "expected"].item() == 240.38


def test_detector_flags_spike_without_using_later_observations():
    dates = pd.date_range("2025-01-01", periods=70)
    values = [100 + 10 * day.day_of_week + (index % 3) for index, day in enumerate(dates)]
    spike = dates[60]
    values[60] = 500
    metrics = pd.DataFrame({
        "date": dates, "channel": "website", "metric": "orders", "value": values,
    })
    detected = detect_alerts(metrics)
    through_spike = detected.loc[detected.date <= spike]
    assert through_spike.date.tolist() == [spike]
    assert through_spike.iloc[0].expected == sum(values[60 - lag] for lag in (7, 14, 21, 28)) / 4
    pd.testing.assert_frame_equal(through_spike, detect_alerts(metrics.iloc[:61]))
    truth = pd.DataFrame({"date": [spike, dates[-1]], "channel": "website", "metric": "orders"})
    assert alert_comparison(through_spike, truth)["match"].tolist() == ["both", "left_only"]
