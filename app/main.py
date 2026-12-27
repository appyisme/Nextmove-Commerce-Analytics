"""Streamlit dashboard for the synthetic NextMove Commerce dataset."""

import json
import sqlite3
import sys
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import streamlit as st

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.charts import CHANNEL_NAMES, channel_bars, trend
from app.components import (
    callout,
    data_footer,
    date_label,
    empty_state,
    evidence_value,
    indian_number,
    kpi_card,
    page_header,
    percent,
    priority_badge,
    product_header,
    responsive_table,
    section_heading,
)
from app.components import money as format_money
from app.delivery_risk import delivery_risk_page
from app.methodology import methodology
from app.olist_page import real_data_page
from app.theme import load_theme
from data.generate import generate
from nextmove.anomalies import ALERT_THRESHOLD, alert_comparison
from nextmove.budget import budget_shift, fit_curves
from nextmove.delivery_risk.publish import PUBLISHED_PATH
from nextmove.kpis import channel_profit, daily_net_revenue, profit_totals, weekly_roas

DATA = Path(__file__).resolve().parents[1] / "data"
VERSION_FILE = DATA.parent / "VERSION"
GUIDE = "How to read this app"
MODEL_NAMES = {
    "actual": "Actual revenue",
    "last_week": "Same weekday last week",
    "four_week_average": "Four-week weekday average",
    "prophet": "Prophet",
    "xgboost": "XGBoost",
}
PAGES = {
    GUIDE: "A quick guide to the data, the dashboard and its limits.",
    "Overview": "Revenue, advertising spend and contribution across your sales channels.",
    "Channel profit": "Compare advertising efficiency with the money each channel keeps.",
    "Forecast": "Compare revenue models and weekday baselines over a 14-day forecast.",
    "Alerts": "Review detected deviations alongside the injected anomaly labels.",
    "Budget planner": "Explore how a weekly transfer could affect revenue and contribution.",
    "Next moves": "Review ranked recommendations and the evidence behind each action.",
    "Real data": "Upload the public Olist CSVs to explore order and delivery performance.",
    "Delivery risk": "Assess late-delivery forecasts and alert policies on Olist orders.",
}


@st.cache_resource
def prepare_database(directory: Path) -> Path:
    path = directory / "nextmove.db"
    if not path.is_file():
        with st.spinner("Creating the synthetic database for the first time…", show_time=True):
            directory.mkdir(parents=True, exist_ok=True)
            # The generator writes all fixtures. Publish only files that are missing.
            with TemporaryDirectory(dir=directory) as temporary:
                staging = Path(temporary)
                generate(output_dir=staging)
                for name in ("anomalies_truth.csv", "scenarios_truth.csv", "nextmove.db"):
                    target = directory / name
                    if not target.exists():
                        (staging / name).replace(target)
    return path


@st.cache_data
def history(path: Path, modified: int) -> pd.DataFrame:
    with closing(sqlite3.connect(path)) as db:
        return daily_net_revenue(db)


@st.cache_data
def synthetic_currency(path: Path, modified: int) -> str:
    with closing(sqlite3.connect(path)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dataset_metadata'"
        ).fetchone():
            return "INR"  # Synthetic databases created before currency metadata.
        metadata = db.execute("SELECT source, currency FROM dataset_metadata").fetchall()
        if metadata != [("synthetic", "INR")]:
            raise sqlite3.DatabaseError("Expected a synthetic INR dataset.")
        return metadata[0][1]


@st.cache_data
def profit_range(path: Path, modified: int, start: str, end: str) -> pd.DataFrame:
    with closing(sqlite3.connect(path)) as db:
        return channel_profit(db, start, end)


@st.cache_data
def weekly_history(path: Path, modified: int) -> pd.DataFrame:
    with closing(sqlite3.connect(path)) as db:
        return weekly_roas(db)


@st.cache_data
def curves_for(path: Path, modified: int):
    return fit_curves(weekly_history(path, modified))


@st.cache_data
def read_csv(path: Path, modified: int, dates: tuple[str, ...], dtype=None) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=list(dates), dtype=dtype)


def artifact(filename, command, required, dates=(), dtype=None):
    path = DATA / filename
    try:
        frame = read_csv(path, path.stat().st_mtime_ns, dates, dtype)
        if not set(required).issubset(frame.columns):
            raise ValueError("Required columns are missing.")
    except (OSError, ValueError):
        empty_state(f"{filename} is missing or unreadable. Run {command} from the repository root.")
        return None
    return frame


def filters(daily: pd.DataFrame):
    start, end = daily["date"].agg(["min", "max"]).dt.date
    with st.container(border=True, key="dashboard_filters"):
        left, right = st.columns(2)
        selected = left.date_input(
            "Order and spend dates", value=(start, end), min_value=start, max_value=end,
            format="DD/MM/YYYY",
        )
        channels = right.multiselect(
            "Sales channels", list(CHANNEL_NAMES), default=list(CHANNEL_NAMES),
            format_func=CHANNEL_NAMES.get,
        )
    if len(selected) != 2 or not channels:
        empty_state("Select a start and end date and at least one sales channel.")
        return None
    st.caption(f"{date_label(selected[0])} to {date_label(selected[1])}, inclusive")
    return tuple(day.isoformat() for day in selected), channels


def roas_label(value) -> str:
    return "—" if pd.isna(value) else f"{value:.2f}×"


def kpis(items, key):
    with st.container(key=f"kpis_{key}"):
        for column, (label, value) in zip(st.columns(len(items)), items, strict=True):
            kpi_card(column, label, value)


def show_table(frame, labels, formats=None, *, caption, download_slug=None):
    displayed = frame[list(labels)].copy()
    for field, formatter in (formats or {}).items():
        displayed[field] = displayed[field].map(formatter)
    responsive_table(displayed.rename(columns=labels), caption=caption, download_slug=download_slug)


def labelled_channels(frame):
    return frame.assign(channel=frame.channel.map(CHANNEL_NAMES).fillna(frame.channel))


def overview(profit, daily, weekly, start, end, channels, bounds, currency) -> None:
    money = partial(format_money, currency=currency)
    totals = profit_totals(profit)
    with st.container(key="kpis_overview"):
        columns = st.columns(4)
        for index, field, label in (
            (0, "net_revenue", "Net revenue"), (1, "ad_spend", "Ad spend"),
            (3, "contribution_margin", "Contribution margin"),
        ):
            value = totals[field]
            full = money(value)
            concise = money(value, compact=True)
            kpi_card(columns[index], label, concise, caption=full if concise != full else None)
        kpi_card(columns[2], "Blended ROAS", roas_label(totals["roas"]))
    methodology("overview")
    section_heading("Revenue and contribution")
    # Match the SQLite week keys against the dates actually covered by each week.
    dates = pd.Series(pd.date_range(*bounds), name="date")
    calendar = dates.groupby(dates.dt.strftime("%Y-%W")).agg(["min", "max"])
    complete = calendar.index[calendar["min"].ge(pd.Timestamp(start))
                              & calendar["max"].le(pd.Timestamp(end))]
    selected = weekly.loc[weekly.week.isin(complete) & weekly.channel.isin(channels)]
    if selected.empty:
        empty_state("Select dates covering a recorded week to compare weekly revenue and margin.")
    else:
        names = {"net_revenue": "Net revenue", "contribution_margin": "Contribution margin"}
        series = (selected.groupby("week", as_index=False)[list(names)].sum()
                  .melt(id_vars="week", var_name="series", value_name="amount"))
        series["date"] = series.week.map(calendar["min"])
        series["series"] = series.series.map(names)
        series["display_value"] = series.amount.map(money)
        trend(series, value="amount", series="series", title="Weekly amount (₹)",
              order=list(names.values()))
        st.caption("Weekly totals cover the selected channels and recorded weeks within the date range.")
        methodology("weekly")
    if not daily.empty:
        with st.expander("Daily net revenue by channel"):
            daily = labelled_channels(daily).assign(display_value=daily.net_revenue.map(money))
            trend(daily, value="net_revenue", series="channel", title="Daily net revenue (₹)",
                  order=list(CHANNEL_NAMES.values()), channel_palette=True)
        methodology("daily")
    section_heading("Channel comparison")
    show_table(labelled_channels(profit), {
        "channel": "Channel", "net_revenue": "Net revenue", "ad_spend": "Ad spend",
        "roas": "ROAS", "contribution_margin": "Contribution margin",
    }, {"net_revenue": money, "ad_spend": money, "roas": roas_label,
        "contribution_margin": money}, caption="Channel comparison")


def channel_profit_page(profit: pd.DataFrame, currency: str) -> None:
    money = partial(format_money, currency=currency)
    callout("How contribution is calculated",
            "Contribution subtracts cost of goods, ad spend and fees on every order status.")
    chart = labelled_channels(profit)
    with st.container(key="profit_charts"):
        left, right = st.columns(2)
        with left:
            section_heading("Blended ROAS")
            channel_bars(chart.assign(display_value=chart.roas.map(roas_label)), "roas",
                         "Revenue per ₹1 spent")
        with right:
            section_heading("Contribution margin")
            channel_bars(chart.assign(display_value=chart.contribution_margin.map(money)),
                         "contribution_margin", "Contribution (₹)")
    methodology("profit")
    losses = chart.loc[chart.contribution_margin < 0]
    if not losses.empty:
        detail = ", ".join(f"{row.channel} ({roas_label(row.roas)} ROAS, "
                           f"{money(row.contribution_margin)} contribution)"
                           for row in losses.itertuples(index=False))
        callout("Negative contribution", f"For the selected dates: {detail}.", warning=True)
    chart["rto_rate"] *= 100
    show_table(chart, {
        "channel": "Channel", "roas": "ROAS", "contribution_margin": "Contribution margin",
        "net_revenue": "Net revenue", "ad_spend": "Ad spend", "cogs": "Cost of goods sold",
        "fees": "Order fees", "rto_rate": "RTO rate",
    }, {"roas": roas_label, "contribution_margin": money, "net_revenue": money, "ad_spend": money,
        "cogs": money, "fees": money, "rto_rate": percent},
        caption="Channel profit", download_slug="channel-profit")


def forecast_page(currency: str) -> None:
    money = partial(format_money, currency=currency)
    command = "python -m nextmove.forecast.backtest"
    forecasts = artifact("forecasts.csv", command,
                         ("origin", "date", "channel", "model", "window", "actual", "prediction"),
                         ("origin", "date"))
    if forecasts is None:
        return
    scores = artifact("backtest_results.csv", command, ("channel", "model", "mape_pct", "wape_pct"))
    if scores is None:
        return
    with st.container(key="forecast_filters"):
        left, right = st.columns(2)
        channel = left.selectbox("Sales channel", CHANNEL_NAMES, format_func=CHANNEL_NAMES.get)
        period = right.radio(
            "Forecast window", ["Latest backtest fold", "14 days after dataset end"], horizontal=True
        )
    window = "holdout" if period == "Latest backtest fold" else "forward"
    rows = forecasts.loc[(forecasts.channel == channel) & (forecasts.window == window)]
    if rows.empty:
        empty_state("No forecasts are available for this channel and window.")
        return
    chart = rows.pivot(index="date", columns="model", values="prediction")
    if window == "holdout":
        chart["actual"] = rows.groupby("date")["actual"].first()
    series = (chart.rename(columns=MODEL_NAMES).reset_index()
              .melt(id_vars="date", var_name="model", value_name="amount"))
    series["display_value"] = series.amount.map(money)
    st.caption(f"Forecast origin {date_label(rows.origin.min())} · synthetic dataset")
    trend(series, value="amount", series="model", title="Net revenue (₹)",
          order=[name for name in MODEL_NAMES.values() if name in series.model.values])
    methodology("forecast")
    section_heading("Backtest error across eight origins")
    results = scores.loc[scores.channel == channel].assign(model=lambda df: df.model.map(MODEL_NAMES))
    if results.empty:
        empty_state("No backtest scores are available for this channel.")
    else:
        show_table(results, {"model": "Model", "wape_pct": "WAPE", "mape_pct": "MAPE"},
                   {"wape_pct": percent, "mape_pct": percent}, caption="Backtest error")
        methodology("backtest")
    callout("How to read these scores",
            "The data is synthetic and all scored folds follow the festive window. MAPE averages "
            "daily percentage errors. WAPE measures the absolute miss per ₹100 of actual revenue.")


def alert_value(metric, value, currency):
    return format_money(value, currency=currency) if metric == "ad_spend" else indian_number(value)


def alerts_page(currency: str) -> None:
    keys = ("date", "channel", "metric")
    truth = artifact("anomalies_truth.csv", "python -m data.generate",
                     (*keys, "label", "baseline", "observed"), ("date",))
    if truth is None:
        return
    detected = artifact("detected_anomalies.csv", "python -m nextmove.anomalies",
                        (*keys, "z_score", "observed", "expected"), ("date",))
    if detected is None:
        return
    versions = detected.get("detector_version", pd.Series(dtype=str)).dropna().unique()
    version_label = ", ".join(sorted(versions)) if len(versions) else "Unavailable in this CSV"
    st.caption(f"Detector version · {version_label}")
    st.caption(f"Alert cutoff · absolute z-score ≥ {ALERT_THRESHOLD:g}")
    comparison = alert_comparison(detected.drop(columns=["detector_version"], errors="ignore"), truth)
    matches = comparison["match"].eq("both").sum()
    kpis([("Detected alerts", len(detected)), ("Labelled anomalies", len(truth)),
          ("Exact matches", int(matches))], "alerts")
    methodology("alerts")
    callout("How alerts are matched",
            "Alerts match labels on date, channel and metric. V2 adjusts the expected volume "
            "for scheduled promotions before scoring deviations.")
    if comparison.empty:
        empty_state("No alerts or labelled anomalies are available.")
        return
    comparison = labelled_channels(comparison)
    comparison["match"] = comparison["match"].map({
        "both": "●  Matched label", "left_only": "○  Labelled only", "right_only": "△  Detected only",
    })
    for field in ("baseline", "observed_label", "expected", "observed_detected"):
        comparison[field] = [alert_value(metric, value, currency) for metric, value in
                             zip(comparison.metric, comparison[field], strict=True)]
    show_table(comparison, {
        "date": "Date", "channel": "Channel", "metric": "Metric", "match": "Result",
        "label": "Injected label", "z_score": "Residual z-score", "baseline": "Label baseline",
        "observed_label": "Label observed", "expected": "Detector expected",
        "observed_detected": "Detector observed",
    }, {"date": date_label, "z_score": lambda value: indian_number(value, 2)}, caption="Alert comparison")


def planner_page(path: Path, currency: str) -> None:
    money = partial(format_money, currency=currency)
    try:
        curves = curves_for(path, path.stat().st_mtime_ns)
    except ValueError as error:
        empty_state(str(error))
        return
    if len(curves) < 2:
        empty_state("At least two fitted channels are needed for a transfer.")
        return
    with st.container(border=True, key="budget_controls"):
        st.caption("Starting budgets are each channel’s historical median weekly spend.")
        left, right = st.columns(2)
        source = left.selectbox("Move from", list(curves), format_func=CHANNEL_NAMES.get)
        destination = right.selectbox("Move to", [key for key in curves if key != source],
                                      format_func=CHANNEL_NAMES.get)
        share = st.slider("Share of source budget to move (%)", 0, 100, 10)
    amount = curves[source].baseline_spend * share / 100
    scenario = budget_shift(curves, source, destination, amount)
    kpis([("Budget moved", money(amount)),
          ("Projected revenue change", money(scenario.revenue_change.sum())),
          ("Projected contribution change", money(scenario.contribution_change.sum()))], "budget")
    methodology("budget")
    section_heading("Weekly budget before and after")
    show_table(labelled_channels(scenario), {
        "channel": "Channel", "baseline_spend": "Starting spend", "proposed_spend": "Proposed spend",
        "revenue_change": "Revenue change", "contribution_change": "Contribution change",
        "outside_history": "Outside historic range",
    }, {field: money for field in ("baseline_spend", "proposed_spend", "revenue_change",
                                   "contribution_change")}, caption="Weekly budget before and after")
    if scenario.outside_history.any():
        callout("Outside historical range",
                "At least one proposed budget falls outside its historical spend range.", warning=True)
    callout("Historical association only",
            scenario.attrs["model_limits"] + " The table flags budgets outside the historical range.")


def next_moves_page(currency: str) -> None:
    money = partial(format_money, currency=currency)
    callout("About these estimates", "These are estimates from historical, synthetic data.")
    fields = ("priority_rank", "type", "entity", "action", "impact_low", "impact_base",
              "impact_high", "confidence", "confidence_reason", "evidence", "alert_keys",
              "impact_method", "assumptions", "caveats")
    records = artifact("recommendations.csv", "python -m nextmove.recommendations", fields,
                       dtype={"entity": str})
    if records is None:
        return
    if records.empty:
        empty_state("No recommendations met the evidence requirements.")
        return
    with st.container(key="recommendation_filters"):
        left, right = st.columns(2)
        types = left.multiselect("Recommendation types", sorted(records.type.unique()))
        entities = right.multiselect("Entities", sorted(records.entity.unique()))
    rows = records.sort_values("priority_rank")
    if types:
        rows = rows.loc[rows.type.isin(types)]
    if entities:
        rows = rows.loc[rows.entity.isin(entities)]
    if rows.empty:
        empty_state("No recommendations match these filters.")
        return
    impact_fields = {
        "impact_low": "Low impact", "impact_base": "Base impact", "impact_high": "High impact",
    }
    show_table(rows, {
        "priority_rank": "Priority", "entity": "Entity", "action": "Action",
        **impact_fields, "confidence": "Confidence",
    }, {**dict.fromkeys(impact_fields, money), "confidence": str.capitalize},
        caption="Recommendations", download_slug="next-moves")
    methodology("recommendations")
    for row in rows.itertuples(index=False):
        with st.container(border=True):
            priority_badge(row.priority_rank, row.entity, row.confidence)
            st.write(row.action)
            if pd.notna(row.impact_base):
                low, base, high = map(money, (row.impact_low, row.impact_base, row.impact_high))
                st.caption(f"Four-week impact · Low {low} · Base {base} · High {high}")
            else:
                st.caption("Four-week impact · Unpriced")
            with st.expander(f"Evidence and caveats · {row.action}"):
                evidence = pd.DataFrame(json.loads(row.evidence))
                if "value" in evidence:
                    evidence["value"] = evidence["value"].map(evidence_value)
                responsive_table(evidence, caption=f"Evidence for priority {row.priority_rank}")
                if row.type == "anomaly_follow_up":
                    st.caption("Alert keys (channel, metric, date)")
                    st.write(", ".join(json.loads(row.alert_keys)))
                st.write("**Method**", row.impact_method)
                st.write("**Assumptions**", row.assumptions)
                st.write("**Confidence**", row.confidence, row.confidence_reason)
                st.write("**Caveats**", row.caveats)


def financial_page(page, path, currency) -> None:
    modified = path.stat().st_mtime_ns
    daily = history(path, modified)
    if daily.empty:
        empty_state("There are no daily order records in this database.")
        return
    selection = filters(daily)
    if selection is None:
        return
    (start, end), channels = selection
    profit = profit_range(path, modified, start, end)
    profit = profit.loc[profit.channel.isin(channels)]
    if profit.empty:
        empty_state("No order or spend activity for the selected filters.")
    elif page == "Overview":
        relevant = daily.loc[daily.date.between(start, end) & daily.channel.isin(channels)]
        overview(profit, relevant, weekly_history(path, modified), start, end, channels,
                 (daily.date.min(), daily.date.max()), currency)
    else:
        channel_profit_page(profit, currency)


def guide_page() -> None:
    section_heading("What the data is")
    st.write(
        "NextMove uses synthetic orders, traffic and advertising data from data/generate.py. "
        "See docs/data-notes.md for the dataset and its assumptions."
    )
    section_heading("How to use each page")
    st.markdown(
        "- **Overview** · Filter dates and channels to compare revenue, spend, ROAS and contribution.\n"
        "- **Channel profit** · Compare ROAS and contribution, then download the filtered table.\n"
        "- **Forecast** · Choose a channel and window to compare models and backtest errors.\n"
        "- **Alerts** · Compare detected alerts with injected labels and check the detector version.\n"
        "- **Budget planner** · Choose two channels and a transfer share to explore weekly estimates.\n"
        "- **Next moves** · Filter recommendations, open their evidence and download the displayed rows."
        "\n- **Real data** · Upload Olist CSVs to view Brazilian marketplace KPIs in BRL."
        "\n- **Delivery risk** · Review the Olist late-delivery model and alert trade-offs."
    )
    section_heading("Known limitations")
    st.markdown(
        "- The dataset covers one year of history.\n"
        "- Scored forecast folds follow the festive window.\n"
        "- The detector misses some shallow single-day declines.\n"
        "- The budget planner describes historical association. Causal effects require other evidence."
    )
    st.caption(f"Version · {VERSION_FILE.read_text(encoding='utf-8').strip()}")


def main() -> None:
    st.set_page_config(page_title="NextMove Commerce", layout="wide")
    load_theme()
    product_header()
    st.sidebar.title("NextMove Commerce")
    page = st.sidebar.radio("Pages", list(PAGES))
    if page == "Delivery risk":
        page_header(page, PAGES[page])
        delivery_risk_page(DATA / PUBLISHED_PATH)
        return
    if page == "Real data":
        page_header(page, PAGES[page])
        real_data_page()
        return
    st.sidebar.subheader("About this data")
    st.sidebar.caption("All data is synthetic. The dashboard illustrates an Indian e-commerce "
                       "business using simulated orders, traffic and advertising.")
    page_header(page, PAGES[page])
    try:
        path = prepare_database(DATA)
        currency = synthetic_currency(path, path.stat().st_mtime_ns)
        if page == GUIDE:
            guide_page()
        elif page == "Forecast":
            forecast_page(currency)
        elif page == "Alerts":
            alerts_page(currency)
        elif page == "Budget planner":
            planner_page(path, currency)
        elif page == "Next moves":
            next_moves_page(currency)
        else:
            financial_page(page, path, currency)
    except (OSError, sqlite3.Error, pd.errors.DatabaseError):
        empty_state("The database or a required table could not be read. "
                    "Run python -m data.generate from the repository root.")
    data_footer()


if __name__ == "__main__":
    main()
