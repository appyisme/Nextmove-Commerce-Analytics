"""Deterministic recommendations backed by historical KPI evidence."""

import logging
from dataclasses import replace
from itertools import permutations
from math import floor, isfinite
from sqlite3 import Connection

import pandas as pd

from nextmove.budget import MODEL_LIMITS, budget_shift, fit_curves
from nextmove.kpis import (
    channel_profit,
    daily_net_revenue,
    inventory_days_of_cover,
    weekly_channel_kpis,
    weekly_roas,
)
from nextmove.recommendations.config import Config

LOG = logging.getLogger(__name__)
COLUMNS = [
    "id", "type", "entity", "action", "priority_rank", "evidence", "impact_low",
    "impact_base", "impact_high", "impact_method", "assumptions", "confidence",
    "confidence_reason", "caveats", "alert_keys",
]
CONFIDENCE = {"low": 0, "medium": 1, "high": 2}
DAYS_PER_WEEK = 7


def _evidence(name, value, window, source):
    return {"metric": name, "value": float(value), "time_window": window, "source": source}


def _record(kind, entity, action, evidence, method, assumptions, confidence, reason, caveats,
            weekly_values=None, multiplier=1, alert_id=None):
    values = (None, None, None)
    if weekly_values is not None:
        values = tuple(round(float(value) * multiplier, 2) for value in (
            weekly_values.min(), weekly_values.median(), weekly_values.max(),
        ))
    return {
        "id": f"{kind}:{alert_id or entity}",
        "type": kind,
        "entity": entity,
        "action": action,
        "evidence": evidence,
        "impact_low": values[0],
        "impact_base": values[1],
        "impact_high": values[2],
        "impact_method": method,
        "assumptions": assumptions,
        "confidence": confidence,
        "confidence_reason": reason,
        "caveats": caveats,
        "alert_keys": [],
    }


def _sample(rule, entity, rows, cfg):
    if len(rows) >= cfg.min_weeks and rows["orders"].sum() >= cfg.min_orders:
        return True
    LOG.info("Skip %s for %s: %s weeks and %s orders (minimum %s weeks and %s orders)",
             rule, entity, len(rows), rows["orders"].sum(), cfg.min_weeks, cfg.min_orders)
    return False


def _losses(recent, totals, window, cfg):
    for channel, weeks in recent.groupby("channel"):
        if not _sample("loss_making_spend", channel, weeks, cfg) or channel not in totals.index:
            continue
        summary = totals.loc[channel]
        if not (summary.roas > cfg.healthy_roas and summary.contribution_margin < 0):
            continue
        yield _record(
            "loss_making_spend", channel, f"Reduce ad spend on {channel} and review its order costs.",
            [_evidence("Blended ROAS", summary.roas, window, "channel_profit"),
             _evidence("Contribution margin", summary.contribution_margin, window, "channel_profit"),
             _evidence("Placed orders", weeks.orders.sum(), window, "v_weekly_channel_kpis")],
            f"{cfg.horizon_weeks} × min/median/max of weekly max(0, −contribution margin).",
            "The observed loss run rate persists, and the loss can be avoided.",
            "medium", "Observed orders, fees and spend support the loss diagnosis.",
            "The range is a loss exposure scenario. Reducing spend can also reduce sales.",
            weeks.contribution_margin.mul(-1).clip(lower=0), cfg.horizon_weeks,
        )


def _restocks(recent, stock, as_of, window, cfg):
    for sku, weeks in recent.groupby("sku"):
        if not _sample("restock_risk", sku, weeks, cfg):
            continue
        if sku not in stock.index:
            LOG.info("Skip restock_risk for %s: no inventory snapshot", sku)
            continue
        snapshot = stock.loc[sku]
        age = (as_of - pd.Timestamp(snapshot.snapshot_date)).days
        if age > cfg.max_snapshot_age_days or not isfinite(snapshot.days_of_cover):
            LOG.info("Skip restock_risk for %s: stale inventory or insufficient demand", sku)
            continue
        cover = max(0.0, snapshot.days_of_cover - age)
        if cover >= cfg.restock_cover_days or not weeks.orders.gt(0).any():
            continue
        at_risk = max(0, cfg.horizon_weeks * DAYS_PER_WEEK - cover)
        daily = weeks.contribution_margin.clip(lower=0) / DAYS_PER_WEEK
        if daily.median() <= 0:
            continue
        yield _record(
            "restock_risk", sku, f"Restock {sku} before its estimated inventory cover runs out.",
            [_evidence("Inventory days of cover at snapshot", snapshot.days_of_cover,
                       snapshot.snapshot_date, "v_inventory_days_of_cover"),
             _evidence("Delivered orders", weeks.orders.sum(), window, "v_weekly_sku_contribution"),
             _evidence("Median weekly contribution", weeks.contribution_margin.median(),
                       window, "v_weekly_sku_contribution")],
            "Min/median/max of weekly max(0, contribution) ÷ 7, multiplied by "
            f"max(0, {cfg.horizon_weeks * DAYS_PER_WEEK} − age-adjusted cover).",
            "Stock falls at the recent rate and stays unavailable after depletion without a restock.",
            "medium", "Recent sales and an inventory snapshot support the risk signal.",
            "Contribution excludes ad spend. Supplier lead times and restock costs are unavailable.",
            daily, at_risk,
        )


def _cod(recent, window, cfg):
    if recent.empty:
        LOG.info("Skip cod_tightening: no recent COD orders with a three-digit pincode prefix")
    for cluster, weeks in recent.groupby("cluster"):
        if not _sample("cod_tightening", cluster, weeks, cfg):
            continue
        gap = weeks.rto_rate - weeks.overall_rto_rate
        if gap.median() < cfg.cod_rto_gap:
            continue
        if not weeks.rto_orders.eq(weeks.costed_rto_orders).all():
            LOG.info("Skip cod_tightening for %s: incomplete shipping or ad-cost data", cluster)
            continue
        cost = (weeks.avg_rto_shipping + weeks.avg_rto_ad).fillna(0)
        evidence = [_evidence(label, value, window, "v_weekly_cod_clusters") for label, value in (
            ("Median weekly cluster COD RTO rate", weeks.rto_rate.median()),
            ("Median weekly overall COD RTO rate", weeks.overall_rto_rate.median()),
            ("Median weekly excess RTO rate", gap.median()),
            ("Cluster COD orders", weeks.orders.sum()),
        )]
        yield _record(
            "cod_tightening", cluster, f"Add a COD confirmation step for pincode cluster {cluster}.",
            evidence,
            f"{cfg.horizon_weeks} × min/median/max of weekly COD orders × positive excess "
            "RTO rate × average RTO shipping and allocated ad cost.",
            "Cluster RTO falls to the same week's overall COD rate at unchanged order volume.",
            "low", "Channel-day ad spend is allocated evenly across placed orders.",
            "Shipping fee represents both legs together. Already-spent ads are sunk costs, "
            "so the estimate measures exposure rather than recoverable cash.",
            weeks.orders * gap.clip(lower=0) * cost, cfg.horizon_weeks,
        )


def _budget(history, recent, window, cfg):
    curves = {}
    for channel, rows in recent.groupby("channel"):
        if _sample("budget_shift", channel, rows, cfg):
            try:
                curves.update(fit_curves(history.loc[history.channel == channel]))
            except ValueError as exc:
                LOG.info("Skip budget_shift for %s: %s", channel, exc)
    if len(curves) < 2:
        LOG.info("Skip budget_shift: fewer than two eligible fitted channels")
    for source, destination in permutations(sorted(curves), 2):
        left, right = curves[source], curves[destination]
        aligned = recent.loc[recent.channel.isin([source, destination])].pivot(
            index="week", columns="channel", values="ad_spend"
        ).dropna()
        if len(aligned) < cfg.min_weeks:
            LOG.info("Skip budget_shift %s to %s: too few shared weeks", source, destination)
            continue
        capacity = min(aligned[source].min() - left.min_spend,
                       right.max_spend - aligned[destination].max())
        amount = floor(100 * min(capacity, aligned[source].median() * cfg.budget_transfer_share)) / 100
        if amount <= 0:
            LOG.info("Skip budget_shift %s to %s: no in-range capacity", source, destination)
            continue
        changes = []
        for source_spend, destination_spend in aligned[[source, destination]].itertuples(
            index=False, name=None
        ):
            anchors = {
                source: replace(left, baseline_spend=source_spend),
                destination: replace(right, baseline_spend=destination_spend),
            }
            scenario = budget_shift(anchors, source, destination, amount)
            if scenario.outside_history.any():
                break
            changes.append(scenario.contribution_change.sum())
        values = pd.Series(changes, dtype=float)
        if len(values) != len(aligned) or values.median() <= 0:
            continue
        yield _record(
            "budget_shift", source,
            f"Trial a weekly transfer of ₹{amount:,.2f} from {source} to {destination}.",
            [_evidence("Candidate weekly transfer", amount, window, "budget_shift"),
             _evidence("Median weekly contribution change", values.median(), window, "budget_shift"),
             _evidence("Shared historical weeks", len(aligned), window, "v_weekly_roas")],
            f"{cfg.horizon_weeks} × min/median/max of the planner's weekly total contribution "
            "changes at each recent week's starting budgets.",
            "The same transfer repeats weekly and both proposed spends stay within observed ranges.",
            "low", "The range reflects recent spend scenarios using fitted historical curves.",
            MODEL_LIMITS + " The curves show association rather than causation.",
            values, cfg.horizon_weeks, alert_id=f"{source}:{destination}",
        ) | {"_destination": destination}


def _recent_window(as_of, cfg):
    # For a Sunday as-of date the Sunday itself completes the week.
    end = as_of - pd.Timedelta(days=(as_of.day_of_week + 1) % DAYS_PER_WEEK)
    start = end - pd.Timedelta(weeks=cfg.lookback_weeks) + pd.Timedelta(days=1)
    keys = pd.date_range(start, end, freq="W-MON").strftime("%Y-%W")
    return start, end, keys


def _eligible_alerts(alerts, weekly, as_of, cfg):
    if alerts.empty:
        return
    first = as_of - pd.Timedelta(days=cfg.anomaly_days - 1)
    rows = alerts.loc[alerts.date.between(first, as_of)]
    for alert in rows.sort_values(["date", "channel", "metric"]).itertuples(index=False):
        _, _, keys = _recent_window(alert.date - pd.Timedelta(days=1), cfg)
        history = weekly.loc[(weekly.channel == alert.channel) & weekly.week.isin(keys)]
        key = _alert_key(alert)
        if not _sample("anomaly_follow_up", key, history, cfg):
            continue
        yield alert


def _alert_key(alert):
    return f"{alert.channel}:{alert.metric}:{alert.date.date().isoformat()}"


def _incident_groups(alerts, gap_days):
    groups = {}
    for alert in sorted(alerts, key=lambda row: (row.date, row.channel, row.metric)):
        incidents = groups.setdefault((alert.channel, alert.z_score > 0), [])
        if not incidents or (alert.date - incidents[-1][-1].date).days > gap_days:
            incidents.append([])
        incidents[-1].append(alert)
    return [group for groups_for_channel in groups.values() for group in groups_for_channel]


def _alerts(alerts, weekly, as_of, cfg):
    eligible = _eligible_alerts(alerts, weekly, as_of, cfg)
    for incident in _incident_groups(eligible, cfg.anomaly_merge_gap_days):
        alert = max(incident, key=lambda row: abs(row.z_score))
        day = alert.date.date().isoformat()
        start = incident[0].date.date().isoformat()
        end = incident[-1].date.date().isoformat()
        time_window = start if start == end else f"{start} to {end}"
        metrics = ", ".join(sorted({item.metric.replace("_", " ") for item in incident}))
        yield _record(
            "anomaly_follow_up", alert.channel,
            f"Investigate the {metrics} incident for {alert.channel} from {start}.",
            [_evidence(f"Observed {alert.metric}", alert.observed, day, "detect_alerts"),
             _evidence(f"Expected {alert.metric}", alert.expected, day, "detect_alerts"),
             _evidence("Residual z-score", alert.z_score, day, "detect_alerts"),
             _evidence("Alerts in incident", len(incident), time_window, "detect_alerts")],
            "No monetary estimate is supported by the alert.",
            "The detector compares the observation with its recent seasonal baseline.",
            "medium", "The alert has a measured deviation and adequate prior order history.",
            "A cooldown can combine unrelated events. Promotions and data issues can also alert.",
            alert_id=_alert_key(incident[0]),
        ) | {"alert_keys": [_alert_key(item) for item in incident]}


def _rank(records):
    def key(row):
        impact = row["impact_base"]
        return impact is None, -(impact or 0), -CONFIDENCE[row["confidence"]], row["id"]

    selected = []
    occupied = set()
    ids = set()
    for row in sorted(records, key=key):
        if row["id"] in ids:
            continue
        entities = set()
        if row["type"] in {"loss_making_spend", "budget_shift"}:
            entities = {row["entity"]}
            if "_destination" in row:
                entities.add(row["_destination"])
        if occupied & entities:
            LOG.info("Skip %s: overlaps a stronger channel spend recommendation", row["id"])
            continue
        occupied.update(entities)
        ids.add(row["id"])
        selected.append(row | {"priority_rank": len(selected) + 1})
    return pd.DataFrame(selected, columns=COLUMNS)


def recommend(
    db: Connection, alerts: pd.DataFrame, config: Config | None = None, as_of=None,
) -> pd.DataFrame:
    """Return ranked recommendations using a data-relative cutoff and precomputed alerts."""
    config = Config() if config is None else config
    daily = daily_net_revenue(db)
    if daily.empty:
        LOG.info("Skip recommendations: no daily revenue history")
        return _rank([])
    last = daily.date.max()
    as_of = pd.Timestamp(last if as_of is None else as_of).normalize()
    if not daily.date.min() <= as_of <= last:
        raise ValueError("The as-of date must fall within the observed order history.")
    start, end, keys = _recent_window(as_of, config)
    kpis = weekly_channel_kpis(db)
    weekly = weekly_roas(db).merge(kpis[["week", "channel", "orders"]], how="left",
                                  on=["week", "channel"])
    weekly["orders"] = weekly["orders"].fillna(0)
    # Exclude partial weeks at both dataset boundaries from the fit and recent samples.
    first = daily.date.min()
    first_monday = first + pd.Timedelta(days=(-first.day_of_week) % DAYS_PER_WEEK)
    start = max(start, first_monday)
    window = f"{start.date()} to {end.date()}"
    history = weekly.loc[weekly.week.between(
        first_monday.strftime("%Y-%W"), end.strftime("%Y-%W")
    )]
    keys = keys[keys >= first_monday.strftime("%Y-%W")]
    recent = history.loc[history.week.isin(keys)]
    totals = channel_profit(db, str(start.date()), str(end.date())).set_index("channel")
    stock = inventory_days_of_cover(db)
    stock = (stock.loc[pd.to_datetime(stock.snapshot_date) <= as_of]
             .sort_values("snapshot_date").drop_duplicates("sku", keep="last").set_index("sku"))
    sku = pd.read_sql_query("SELECT * FROM v_weekly_sku_contribution", db)
    cod = pd.read_sql_query("SELECT * FROM v_weekly_cod_clusters", db)
    return _rank([
        *_losses(recent, totals, window, config),
        *_restocks(sku.loc[sku.week.isin(keys)], stock, as_of, window, config),
        *_cod(cod.loc[cod.week.isin(keys)], window, config),
        *_budget(history, recent, window, config),
        *_alerts(alerts, history, as_of, config),
    ])
