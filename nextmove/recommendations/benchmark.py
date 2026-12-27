"""Evaluate anomaly incidents and scenario recovery without using truth in the rules."""

import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from data.generate import HOLDOUT_SEED, generate
from nextmove.anomalies import ALERT_THRESHOLD, detect_alerts, score_alert_metrics
from nextmove.kpis import daily_alert_metrics, weekly_channel_kpis
from nextmove.recommendations import (
    _alert_key,
    _eligible_alerts,
    _incident_groups,
    recommend,
)
from nextmove.recommendations.config import Config

ANOMALY_HEADING = "## Anomaly detection benchmark (v1)"
RECOMMENDATION_HEADING = "## Recommendation engine benchmark"
TRANSFER_HEADING = "## Seed 101 transfer check"
LEGACY_NOTE = (
    "This section describes the legacy detector. "
    "See [Promotion-adjusted anomaly detection (v2)]"
    "(#promotion-adjusted-anomaly-detection-v2) for the current detector."
)


def _matched(groups, truth):
    remaining = set(truth)
    matched = set()
    for group in groups:
        candidates = sorted(remaining.intersection(group))
        if candidates:
            key = candidates[0]
            matched.add(key)
            remaining.remove(key)
    return matched


def _percentage(numerator, denominator):
    return f"{numerator / denominator:.2%}" if denominator else "—"


def _anomaly_audit(metrics, alerts, truth, weekly, as_of):
    cfg = Config()
    by_key = {_alert_key(row): row for row in truth.itertuples(index=False)}
    old_scores = score_alert_metrics(metrics, exclude_festive_history=False, version="v1")
    new_scores = score_alert_metrics(metrics, version="v1")
    legacy = old_scores.loc[old_scores.z_score.abs().ge(ALERT_THRESHOLD)]
    end_truth = {
        key for key, row in by_key.items()
        if 0 <= (as_of - row.date).days < cfg.anomaly_days
    }
    lines = []
    comparisons = [
        ("Legacy year-end follow-ups", legacy, cfg, end_truth),
        ("Updated year-end follow-ups", alerts, cfg, end_truth),
        ("Updated full-year replay", alerts,
         replace(cfg, anomaly_days=(as_of - metrics.date.min()).days + 1), set(by_key)),
    ]
    outcomes = {}
    for label, observed, settings, labels in comparisons:
        eligible = list(_eligible_alerts(observed, weekly, as_of, settings))
        keys = [_alert_key(row) for row in eligible]
        incidents = _incident_groups(eligible, settings.anomaly_merge_gap_days)
        groups = [[_alert_key(row) for row in incident] for incident in incidents]
        raw_matches = _matched([[key] for key in keys], labels)
        merged_matches = _matched(groups, labels)
        outcomes[label] = merged_matches
        raw_count = len(eligible)
        merged_count = len(groups)
        lines.append(
            f"| {label} | {raw_count} | {len(raw_matches)} | {raw_count - len(raw_matches)} | "
            f"{raw_count - merged_count} | {merged_count - len(merged_matches)} | "
            f"{merged_count} | {_percentage(len(raw_matches), raw_count)} | "
            f"{_percentage(len(merged_matches), merged_count)} | "
            f"{_percentage(len(merged_matches), len(labels))} ({len(labels)} eligible) |"
        )

    drop = truth.loc[(truth.channel == "amazon") & (truth.label == "traffic_drop")].iloc[0]
    for scores in (old_scores, new_scores):
        assert ((scores.date == drop.date) & (scores.channel == drop.channel)
                & (scores.metric == drop.metric)).any()
    scores = [
        source.loc[(source.date == drop.date) & (source.channel == drop.channel)
                   & (source.metric == drop.metric)].iloc[0]
        for source in (old_scores, new_scores)
    ]
    drop_result = (
        f"Observed {scores[0].observed:.0f} sessions on {drop.date.date()}. The legacy "
        f"expectation was {scores[0].expected:.2f} (z = {scores[0].z_score:.2f}). "
        f"With festive history excluded, it was {scores[1].expected:.2f} "
        f"(z = {scores[1].z_score:.2f}). "
        f"{'The updated detector flagged it.' if abs(scores[1].z_score) >= ALERT_THRESHOLD else 'The updated detector still missed it.'}"
    )
    exact_labels = {_alert_key(row) for row in alerts.itertuples(index=False)} & set(by_key)
    detector = (
        f"{len(exact_labels)}/{len(alerts)} exact matches for precision "
        f"({_percentage(len(exact_labels), len(alerts))}) and "
        f"{len(exact_labels)}/{len(by_key)} for recall "
        f"({_percentage(len(exact_labels), len(by_key))})."
    )
    label_rows = [
        f"| {row.date.date()} | {row.channel} | {row.label} | "
        f"{'Yes' if key in outcomes['Updated full-year replay'] else 'No'} | "
        f"{'Yes' if key in outcomes['Updated year-end follow-ups'] else 'No'} |"
        for key, row in by_key.items()
    ]
    return lines, drop_result, detector, label_rows


def _scenario_audit(records, scenarios):
    kinds = ("loss_making_spend", "cod_tightening")
    expected = set(zip(scenarios.type, scenarios.entity, strict=True))
    actual = {
        (row.type, row.entity) for row in records.itertuples(index=False) if row.type in kinds
    }
    recovered = ", ".join(f"{kind} / {entity}" for kind, entity in sorted(expected & actual))
    misses = ", ".join(f"{kind} / {entity}" for kind, entity in sorted(expected - actual))
    extras = ", ".join(f"{kind} / {entity}" for kind, entity in sorted(actual - expected))
    return recovered or "None", misses or "None", extras or "None"


def _benchmark(db, alerts, truth, scenarios, records):
    metrics = daily_alert_metrics(db)
    as_of = metrics.date.max()
    return (
        _anomaly_audit(metrics, alerts, truth, weekly_channel_kpis(db), as_of),
        _scenario_audit(records, scenarios),
    )


def held_out_benchmark():
    """Evaluate a separate synthetic run using the already-fixed detector and rules."""
    with TemporaryDirectory() as directory:
        path = Path(directory)
        generate(HOLDOUT_SEED, path)
        truth = pd.read_csv(path / "anomalies_truth.csv", parse_dates=["date"])
        scenarios = pd.read_csv(path / "scenarios_truth.csv", dtype={"entity": str})
        with closing(sqlite3.connect(path / "nextmove.db")) as db:
            alerts = detect_alerts(daily_alert_metrics(db), version="v1")
            return _benchmark(db, alerts, truth, scenarios, recommend(db, alerts))


def write_benchmark(records, alerts, truth, scenarios, db, path):
    reference, planted = _benchmark(db, alerts, truth, scenarios, records)
    holdout, held_out_planted = held_out_benchmark()
    lines = [
        ANOMALY_HEADING, "", LEGACY_NOTE, "",
        ("The legacy detector used the four previous matching weekdays and compared residuals "
         "with up to 56 earlier days (minimum 14). The revised detector excludes the known "
         "10–24 October promotion from both historical baselines but still scores promotion "
         "days. Both use an absolute z-score threshold of 4. The change was fixed on seed 42 "
         "before scoring held-out seed 73. The rules receive no truth labels."), "",
        f"- **Seed 42 detector:** {reference[2]}",
        f"- **Seed 73 detector:** {holdout[2]}", "",
        ("Scoring promotion days against an ordinary-day baseline generates a burst of "
         "unlabelled detections. The incident merge reduces the follow-up queue even when "
         "the underlying alert volume rises."), "",
        "### Amazon traffic-drop coverage", "",
        ("The detector already covered Amazon's daily `sessions`; the original miss was a "
         "threshold miss, rather than an absent input. The promotion made recent residual "
         "variation larger."), "",
        f"- **Seed 42.** {reference[1]}",
        f"- **Seed 73.** {holdout[1]}", "",
        RECOMMENDATION_HEADING, "",
        ("Alerts on the same channel and in the same direction are merged across metrics "
         "when adjacent alert dates are at most three days apart. One recommendation can "
         "claim at most one exact date, channel and metric label from its member alerts. "
         "Year-end recall uses only labels in the 90-day window. Full-year replay uses all "
         "five labels and applies the sample gate using only weeks before each alert."), "",
        ("Raw labelled counts refer to individual exact alert matches. Repeat alerts count "
         "extra members beyond one per incident. Unlabelled incidents are merged groups with "
         "no matched label. Legacy merged metrics show what the cooldown would have done."), "",
    ]
    for seed, report in ((42, reference), (HOLDOUT_SEED, holdout)):
        lines.extend([
            f"### Seed {seed} incident audit", "",
            "Development data.", "",
            ("| Run | Raw follow-ups | Raw labelled | Raw unlabelled | Repeat alerts | Unlabelled incidents | "
             "Merged follow-ups | Raw precision | Incident precision | Incident recall |"),
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            *report[0], "",
        ])
    lines.extend([
        ("Example of a repeat: Amazon ad-spend, order and session increases on 10 October "
         "belong to one Amazon incident, and same-direction alerts on following days extend it. "
         "Flipkart's festival increase is a separate incident and is unlabelled. In the legacy "
         "seed-42 year-end set all 23 follow-ups were unlabelled alert rows. The cooldown "
         "would have removed 20 repeats and left three unlabelled incidents."), "",
        "### Seed 42 label recovery", "", "Development data.", "",
        "| Date | Channel | Label | Full-year replay | Year-end list |",
        "| --- | --- | --- | --- | --- |", *reference[3], "",
        "### Planted scenario recovery", "", "Development data.", "",
        "| Seed | Recovered | Missed | Unexpected spend/COD recommendations |",
        "| --- | --- | --- | --- |",
        f"| 42 | {' | '.join(planted)} |",
        f"| {HOLDOUT_SEED} | {' | '.join(held_out_planted)} |", "",
        "### Published seed-42 recommendations", "", "Development data.", "",
        "| Rule | Count |", "| --- | ---: |",
    ])
    counts = records.type.value_counts()
    for kind in ("loss_making_spend", "restock_risk", "cod_tightening",
                 "budget_shift", "anomaly_follow_up"):
        lines.append(f"| {kind} | {counts.get(kind, 0)} |")
    lines.extend(["", "### Worked examples", ""])
    for row in records.drop_duplicates("type").itertuples(index=False):
        lines.append(f"- **{row.type}** — {row.action}")
        values = ", ".join(f"{item['metric']} {item['value']:,.2f}" for item in row.evidence)
        lines.append(f"  Evidence includes {values}.")
        if pd.notna(row.impact_base):
            lines.append(f"  Four-week low/base/high is ₹{row.impact_low:,.2f} / "
                         f"₹{row.impact_base:,.2f} / ₹{row.impact_high:,.2f}. {row.impact_method}")
        else:
            lines.append("  The follow-up carries no monetary estimate.")
    lines.extend([
        "",
        ("The held-out seed changes the planted loss channel, fee, start date and high-RTO "
         "prefix probabilities while retaining the five anomaly dates and multipliers. It "
         "tests different simulated noise and business scenarios, with limited evidence "
         "about unseen anomaly types. An unlabelled incident can still be operationally useful."),
        "",
    ])
    previous = path.read_text(encoding="utf-8") if path.exists() else ""
    recommendation_start = lines.index(RECOMMENDATION_HEADING)
    pending = {
        ANOMALY_HEADING: "\n".join(lines[:recommendation_start]).rstrip(),
        RECOMMENDATION_HEADING: "\n".join(lines[recommendation_start:]).rstrip(),
    }
    sections = []
    headings = list(re.finditer(r"^## [^\n]+", previous, re.MULTILINE))
    starts = [0, *(heading.start() for heading in headings), len(previous)]
    for start, end in pairwise(starts):
        section = previous[start:end].rstrip()
        if not section:
            continue
        title = section.splitlines()[0]
        if title in (ANOMALY_HEADING, RECOMMENDATION_HEADING):
            if title in pending:
                sections.append(pending.pop(title))
        else:
            sections.append(section)
    sections.extend(pending.values())
    path.write_text("\n\n".join(sections) + "\n", encoding="utf-8")
