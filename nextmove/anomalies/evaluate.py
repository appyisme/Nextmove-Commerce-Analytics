"""Replay fixed anomaly detectors on development datasets or score the final holdout."""

import argparse
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from data.generate import FINAL_HOLDOUT_SEED, generate
from nextmove.anomalies import ALERT_THRESHOLD, detect_alerts, score_alert_metrics
from nextmove.commerce_calendar import DATA, is_festive, load_promo_calendar
from nextmove.kpis import daily_alert_metrics, weekly_channel_kpis
from nextmove.recommendations import _alert_key, _eligible_alerts, _incident_groups
from nextmove.recommendations.benchmark import _matched
from nextmove.recommendations.config import Config

DEVELOPMENT_SEEDS = (42, 73, 101)
SENSITIVITY_CUTOFFS = (2.5, 3.0, 3.5, 4.0, 5.0)


def _counts(total, matched, truth_count):
    return {"tp": len(matched), "fp": total - len(matched), "fn": truth_count - len(matched)}


def evaluate_alerts(alerts, truth, weekly, metrics, calendar):
    """Grade exact daily keys and one-to-one incident matches across the full year."""
    labels = {_alert_key(row): row.label for row in truth.itertuples(index=False)}
    daily_keys = {_alert_key(row): row for row in alerts.itertuples(index=False)}
    end = metrics.date.max()
    span = (end - metrics.date.min()).days + 1
    config = replace(Config(), anomaly_days=span)
    eligible = _eligible_alerts(alerts, weekly, end, config)
    incidents = _incident_groups(eligible, config.anomaly_merge_gap_days)
    groups = [[_alert_key(row) for row in incident] for incident in incidents]
    matched = _matched(groups, labels)
    daily_matched = daily_keys.keys() & labels.keys()
    promo_fp = sum(
        is_festive(row.date.date(), calendar)
        for key, row in daily_keys.items() if key not in labels
    )
    return {
        "daily": _counts(len(daily_keys), daily_matched, len(labels)),
        "incident": _counts(len(groups), matched, len(labels)),
        "promo_fp": promo_fp,
        "daily_missed": [f"{key} ({label})" for key, label in labels.items()
                         if key not in daily_matched],
        "incident_missed": [f"{key} ({label})" for key, label in labels.items()
                            if key not in matched],
    }


def _load_sample(seed, directory):
    schedule = DATA / f"seed{seed}" / "promo_calendar.csv"
    if not schedule.is_file():
        schedule = DATA / "promo_calendar.csv"
    generate(seed, directory, schedule)
    calendar = load_promo_calendar(schedule)
    with closing(sqlite3.connect(directory / "nextmove.db")) as db:
        metrics = daily_alert_metrics(db)
        weekly = weekly_channel_kpis(db)
    return metrics, weekly, calendar


def evaluate_seed(seed, directory, versions):
    holdout = seed == FINAL_HOLDOUT_SEED
    output = directory / "detected_anomalies.csv"
    if holdout and output.exists():
        raise ValueError("A seed-202 detector output already exists. Preserve the single run.")
    metrics, weekly, calendar = _load_sample(seed, directory)

    detected = {version: detect_alerts(metrics, calendar=calendar, version=version)
                for version in versions}
    if holdout:
        detected["v2"].to_csv(output, index=False, float_format="%.6f")
    truth = pd.read_csv(directory / "anomalies_truth.csv", parse_dates=["date"])
    return {version: evaluate_alerts(alerts, truth, weekly, metrics, calendar)
            for version, alerts in detected.items()}


def threshold_sensitivity(seed, directory):
    """Apply development-only cutoffs to one set of v2 scores."""
    metrics, weekly, calendar = _load_sample(seed, directory)
    scores = score_alert_metrics(metrics, calendar=calendar, version="v2")
    truth = pd.read_csv(directory / "anomalies_truth.csv", parse_dates=["date"])
    by_cutoff = {
        cutoff: evaluate_alerts(scores.loc[scores.z_score.abs().ge(cutoff)], truth, weekly,
                                metrics, calendar)
        for cutoff in SENSITIVITY_CUTOFFS
    }
    declines = truth.loc[truth.observed.lt(truth.baseline)].merge(
        scores[["date", "channel", "metric", "z_score"]], on=["date", "channel", "metric"]
    )
    missed = {
        _alert_key(row): float(row.z_score) if pd.notna(row.z_score) else None
        for row in declines.itertuples(index=False)
        if pd.isna(row.z_score) or abs(row.z_score) < ALERT_THRESHOLD
    }
    return {"cutoffs": by_cutoff, "missed_decline_scores_at_default": missed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", choices=("development", "holdout", "sensitivity"))
    args = parser.parse_args()
    if args.sample in {"development", "sensitivity"}:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            if args.sample == "development":
                result = {seed: evaluate_seed(seed, root / str(seed), ("v1", "v2"))
                          for seed in DEVELOPMENT_SEEDS}
            else:
                result = {seed: threshold_sensitivity(seed, root / str(seed))
                          for seed in (*DEVELOPMENT_SEEDS, FINAL_HOLDOUT_SEED)}
    else:
        seed = FINAL_HOLDOUT_SEED
        result = {seed: evaluate_seed(seed, DATA / f"seed{seed}", ("v2",))}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
