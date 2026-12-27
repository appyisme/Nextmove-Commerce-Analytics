"""Exercise the reporting commands with a small, deterministic SQLite fixture."""

import json
import runpy
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pandas as pd
import pytest

from nextmove.anomalies import ALERT_COLUMNS
from nextmove.anomalies import evaluate as anomaly_evaluation
from nextmove.forecast import backtest
from nextmove.recommendations import COLUMNS
from nextmove.recommendations import benchmark as recommendation_benchmark

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "nextmove.db"
TRUTH = "anomalies_truth.csv"
SCENARIOS = "scenarios_truth.csv"
CALENDAR = "promo_calendar.csv"
ALERTS = "detected_anomalies.csv"
START = pd.Timestamp("2025-01-01")
DATES = pd.date_range(START, periods=105)


@pytest.fixture
def sample(tmp_path):
    """Supply enough daily history for all eight folds, with two orders per channel-day."""
    directory = tmp_path / "sample"
    directory.mkdir()
    order_rows = []
    item_rows = []
    fee_rows = []
    session_rows = []
    spend_rows = []
    for index, timestamp in enumerate(DATES):
        day = timestamp.date().isoformat()
        for channel in backtest.CHANNELS:
            for number in range(2):
                order_id = f"{channel}-{index}-{number}"
                order_rows.append((order_id, channel, day, "PREPAID", "DELIVERED"))
                item_rows.append((order_id, "SYN", 1, 50 if index % 2 == 0 else 100))
                fee_rows.append((order_id, 0, 0, 100 if channel == "amazon" else 1))
            sessions = 100 + index % 3
            if channel == "amazon":
                sessions = {65: 12, 80: 250}.get(index, sessions)
            session_rows.append((day, channel, sessions))
            spend_rows.append((day, "synthetic", channel, channel, 10 + index % 3))

    with closing(sqlite3.connect(directory / DATABASE)) as db, db:
        db.executescript((ROOT / "sql/schema.sql").read_text(encoding="utf-8"))
        db.execute("INSERT INTO products VALUES ('SYN', 'Synthetic item', NULL, 15, 100)")
        db.executemany("""
            INSERT INTO orders (order_id, channel, order_date, payment_mode, status)
            VALUES (?, ?, ?, ?, ?)
        """, order_rows)
        db.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?)", item_rows)
        db.executemany("INSERT INTO fees VALUES (?, ?, ?, ?)", fee_rows)
        db.executemany("INSERT INTO sessions VALUES (?, ?, ?)", session_rows)
        db.executemany("""
            INSERT INTO ad_spend (date, ad_platform, sales_channel, campaign, spend)
            VALUES (?, ?, ?, ?, ?)
        """, spend_rows)

    labels = [
        (DATES[index].date().isoformat(), "amazon", "sessions", label, 100 + index % 3, observed)
        for index, label, observed in [(65, "traffic_drop", 12), (80, "traffic_spike", 250)]
    ]
    pd.DataFrame(labels, columns=["date", "channel", "metric", "label", "baseline", "observed"]
                 ).to_csv(directory / TRUTH, index=False)
    (directory / SCENARIOS).write_text("type,entity\nloss_making_spend,amazon\n", encoding="utf-8")
    (directory / CALENDAR).write_text("start_date,end_date,expected_multiplier\n", encoding="utf-8")
    return directory


@pytest.fixture
def tiny_generator(sample):
    """Replace only dataset generation inside commands; retain real SQL and scoring."""
    def generate(seed, directory, calendar=None):
        directory.mkdir(parents=True, exist_ok=True)
        for name in (DATABASE, TRUTH, SCENARIOS):
            copyfile(sample / name, directory / name)

    return generate


def _invoke(monkeypatch, entry, *arguments):
    monkeypatch.setattr(sys, "argv", [entry.__name__, *map(str, arguments)])
    entry()


def _script(monkeypatch, relative_path, *arguments):
    path = ROOT / relative_path
    monkeypatch.setattr(sys, "argv", [str(path), *map(str, arguments)])
    runpy.run_path(str(path), run_name="__main__")


def test_backtest_cli_writes_repeatable_predictions_and_hand_checked_report(sample, monkeypatch):
    histories = []

    def forecast(history, origin, horizon, *, calendar):
        expected_index = DATES[DATES < origin].rename("date")
        pd.testing.assert_index_equal(history.index, expected_index)
        assert history.tolist() == [100 if index % 2 == 0 else 200
                                    for index in range(len(expected_index))]
        assert calendar == ()
        histories.append(origin)
        return pd.Series(80, index=pd.date_range(origin, periods=horizon))

    monkeypatch.setattr(backtest, "prophet_forecast", forecast)
    monkeypatch.setattr(backtest, "xgboost_forecast", forecast)
    summaries = sample / "backtest_results.csv"
    predictions = sample / "forecasts.csv"
    report = sample / "results.md"
    archive = "## Anomaly detection benchmark (v1)\n\nArchived fixture evidence.\n"
    report.write_text(archive, encoding="utf-8")
    args = ("--db", sample / DATABASE, "--promo-calendar", sample / CALENDAR,
            "--csv", summaries, "--predictions", predictions, "--report", report)
    files = (summaries, predictions, report)
    _invoke(monkeypatch, backtest.main, *args)
    first = [path.read_bytes() for path in files]
    _invoke(monkeypatch, backtest.main, *args)
    assert [path.read_bytes() for path in files] == first

    origins = pd.date_range(end=DATES[-1] - pd.Timedelta(days=13), periods=8, freq="7D")
    one_run = [origin for origin in origins for _ in range(6)]
    one_run.extend([DATES[-1] + pd.Timedelta(days=1)] * 6)
    assert histories == one_run * 2
    scores = pd.read_csv(summaries)
    assert scores.columns.tolist() == [
        "channel", "model", "forecasts", "mape_observations", "mape_pct", "wape_pct",
    ]
    row, = scores.loc[(scores.channel == "overall") & (scores.model == "prophet")].itertuples()
    # A forecast of 80 misses actuals of 100 and 200 by 20 and 120, equally often.
    assert row.forecasts == row.mape_observations == 8 * 14 * 3
    assert row.mape_pct == 40
    assert row.wape_pct == pytest.approx(100 * (20 + 120) / (100 + 200))
    published = pd.read_csv(predictions, parse_dates=["origin", "date"])
    assert published.columns.tolist() == [
        "origin", "date", "channel", "model", "actual", "prediction", "window",
    ]
    assert len(published) == 2 * 14 * 3 * 4
    assert published.loc[published.window == "holdout", "origin"].unique().tolist() == [origins[-1]]
    assert published.loc[published.window == "forward", "actual"].isna().all()
    markdown = report.read_text(encoding="utf-8")
    assert "| overall | prophet | 336 | 40.00% | 46.67% |" in markdown
    assert markdown.endswith(archive)

    csv_args = (*args, "--no-report")
    _invoke(monkeypatch, backtest.main, *csv_args)
    assert [path.read_bytes() for path in files] == first


@pytest.mark.parametrize("transfer_first", [False, True])
def test_alert_and_recommendation_scripts_write_repeatable_csvs_and_benchmark(
    sample, tiny_generator, monkeypatch, transfer_first,
):
    monkeypatch.setattr(recommendation_benchmark, "generate", tiny_generator)
    alerts = sample / ALERTS
    output = sample / "recommendations.csv"
    report = sample / "results.md"
    prefix = "# Synthetic fixture results\n"
    archive = recommendation_benchmark.TRANSFER_HEADING + "\n\nArchived transfer.\n"
    benchmark = recommendation_benchmark.ANOMALY_HEADING + "\n\nOld benchmark.\n"
    updated = recommendation_benchmark.RECOMMENDATION_HEADING + "\n\nOld recommendations.\n"
    ordered = [archive, benchmark, updated] if transfer_first else [benchmark, updated, archive]
    later = "## Promotion-adjusted anomaly detection (v2)\n\nPreserved current results.\n"
    report.write_text("\n".join([prefix, *ordered, later]), encoding="utf-8")


    def run_commands():
        _script(monkeypatch, "nextmove/anomalies/__main__.py",
                "--db", sample / DATABASE, "--promo-calendar", sample / CALENDAR,
                "--version", "v1", "--output", alerts)
        _script(monkeypatch, "nextmove/recommendations/__main__.py",
                "--db", sample / DATABASE, "--alerts", alerts, "--truth", sample / TRUTH,
                "--scenarios", sample / SCENARIOS, "--output", output, "--report", report)

    run_commands()
    files = (alerts, output, report)
    first = [path.read_bytes() for path in files]
    run_commands()
    assert [path.read_bytes() for path in files] == first

    detected = pd.read_csv(alerts)
    assert detected.columns.tolist() == [*ALERT_COLUMNS, "detector_version"]
    assert detected.detector_version.unique().tolist() == ["v1"]
    assert set(pd.read_csv(sample / TRUTH).date) <= set(detected.date)
    records = pd.read_csv(output)
    assert records.columns.tolist() == COLUMNS
    assert {"loss_making_spend", "anomaly_follow_up"} <= set(records.type)
    assert all(json.loads(cell) for cell in records.evidence)
    assert all(json.loads(cell) for cell in records.loc[
        records.type == "anomaly_follow_up", "alert_keys"
    ])
    markdown = report.read_text(encoding="utf-8")
    assert markdown.startswith(prefix)
    assert markdown.endswith(later)
    assert markdown.count(archive) == 1
    assert "Old benchmark." not in markdown and "Old recommendations." not in markdown
    assert (markdown.index(archive) < markdown.index(recommendation_benchmark.ANOMALY_HEADING)) == transfer_first
    assert "| 42 | loss_making_spend / amazon | None | None |" in markdown
    assert "| 73 | loss_making_spend / amazon | None | None |" in markdown
    assert "### Worked examples" in markdown


@pytest.mark.parametrize("mode", ["development", "sensitivity", "holdout"])
def test_anomaly_evaluation_cli_is_repeatable(
    mode, sample, tiny_generator, tmp_path, monkeypatch, capsys,
):
    monkeypatch.setattr(anomaly_evaluation, "generate", tiny_generator)
    runs = []
    output_runs = []
    for attempt in range(2):
        root = tmp_path / f"run-{attempt}"
        root.mkdir()
        copyfile(sample / CALENDAR, root / CALENDAR)
        monkeypatch.setattr(anomaly_evaluation, "DATA", root)
        _invoke(monkeypatch, anomaly_evaluation.main, mode)
        runs.append(capsys.readouterr().out)
        if mode == "holdout":
            alert_file = root / f"seed{anomaly_evaluation.FINAL_HOLDOUT_SEED}" / ALERTS
            output_runs.append(alert_file.read_bytes())
            assert pd.read_csv(alert_file).columns.tolist() == ALERT_COLUMNS
            with pytest.raises(ValueError, match="already exists"):
                _invoke(monkeypatch, anomaly_evaluation.main, mode)
            assert alert_file.read_bytes() == output_runs[-1]

    assert runs[0] == runs[1]
    result = json.loads(runs[0])
    if mode == "holdout":
        assert output_runs[0] == output_runs[1]
        assert set(result) == {"202"}
        cases = [result["202"]["v2"]]
    elif mode == "development":
        assert set(result) == {"42", "73", "101"}
        assert all(set(seed) == {"v1", "v2"} for seed in result.values())
        cases = [values["v2"] for values in result.values()]
    else:
        assert set(result) == {"42", "73", "101", "202"}
        cases = []
        for seed in result.values():
            cutoffs = seed["cutoffs"]
            assert list(cutoffs) == ["2.5", "3.0", "3.5", "4.0", "5.0"]
            assert seed["missed_decline_scores_at_default"] == {}
            cases.append(cutoffs["4.0"])

    for case in cases:
        assert set(case) == {"daily", "incident", "promo_fp", "daily_missed", "incident_missed"}
        for level in ("daily", "incident"):
            assert set(case[level]) == {"tp", "fp", "fn"}
            assert case[level]["tp"] == 2
            assert case[level]["fn"] == 0
