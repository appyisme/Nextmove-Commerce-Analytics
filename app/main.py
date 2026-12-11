"""Streamlit dashboard for the synthetic NextMove Commerce dataset."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import streamlit as st

from data.generate import generate
from nextmove.anomalies import alert_comparison
from nextmove.budget import budget_shift, fit_curves
from nextmove.kpis import channel_profit, daily_net_revenue, profit_totals, weekly_roas

DATA = Path(__file__).resolve().parents[1] / "data"
CHANNEL_NAMES = {"website": "Website", "amazon": "Amazon", "flipkart": "Flipkart"}
MODEL_NAMES = {
    "actual": "Actual revenue",
    "last_week": "Same weekday last week",
    "four_week_average": "Four-week weekday average",
    "prophet": "Prophet",
    "xgboost": "XGBoost",
}
INR = "₹%.0f"


@st.cache_resource
def prepare_database(directory: Path) -> Path:
    path = directory / "nextmove.db"
    if not path.is_file():
        generate(output_dir=directory)
    return path


@st.cache_data
def history(path: Path, modified: int) -> pd.DataFrame:
    with closing(sqlite3.connect(path)) as db:
        return daily_net_revenue(db)


@st.cache_data
def profit_range(path: Path, modified: int, start: str, end: str) -> pd.DataFrame:
    with closing(sqlite3.connect(path)) as db:
        return channel_profit(db, start, end)


@st.cache_data
def curves_for(path: Path, modified: int):
    with closing(sqlite3.connect(path)) as db:
        return fit_curves(weekly_roas(db))


@st.cache_data
def read_csv(path: Path, modified: int, dates: tuple[str, ...], dtype=None) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=list(dates), dtype=dtype)


def artifact(filename: str, command: str, dates: tuple[str, ...] = (), dtype=None) -> pd.DataFrame:
    path = DATA / filename
    if not path.is_file():
        st.error(f"{filename} is missing. From the repository root, run `{command}`.")
        st.stop()
    return read_csv(path, path.stat().st_mtime_ns, dates, dtype)


def money(value: float) -> str:
    sign = "−" if value < 0 else ""
    return f"{sign}₹{abs(value):,.0f}"


def filters(daily: pd.DataFrame):
    start, end = daily["date"].agg(["min", "max"]).dt.date
    selected = st.sidebar.date_input(
        "Order and spend dates", value=(start, end), min_value=start, max_value=end
    )
    channels = st.sidebar.multiselect(
        "Sales channels", list(CHANNEL_NAMES), default=list(CHANNEL_NAMES),
        format_func=CHANNEL_NAMES.get,
    )
    if len(selected) != 2 or not channels:
        st.info("Select a start and end date and at least one sales channel.")
        st.stop()
    return tuple(day.isoformat() for day in selected), channels


def overview(profit: pd.DataFrame, daily: pd.DataFrame) -> None:
    st.header("Overview")
    totals = profit_totals(profit)
    columns = st.columns(4, border=True)
    columns[0].metric("Net revenue", money(totals["net_revenue"]))
    columns[1].metric("Ad spend", money(totals["ad_spend"]))
    roas = totals["roas"]
    columns[2].metric("Blended ROAS", f"{roas:.2f}×" if roas is not None else "—")
    columns[3].metric("Contribution margin", money(totals["contribution_margin"]))
    st.subheader("Daily net revenue")
    st.line_chart(daily, x="date", y="net_revenue", color="channel", x_label="Date",
                  y_label="Net revenue (₹)")


def channel_profit_page(profit: pd.DataFrame) -> None:
    st.header("Channel profit")
    st.caption("Contribution subtracts cost of goods, ad spend and fees on every order status.")
    chart = profit.assign(channel=profit["channel"].map(CHANNEL_NAMES))
    left, right = st.columns(2, border=True)
    left.subheader("Blended ROAS")
    left.bar_chart(chart, x="channel", y="roas", x_label="Channel", y_label="Revenue per ₹1 spent")
    right.subheader("Contribution margin")
    right.bar_chart(chart, x="channel", y="contribution_margin", color="#00796b",
                    x_label="Channel", y_label="Contribution (₹)")
    unprofitable = chart.loc[chart["contribution_margin"] < 0, "channel"].tolist()
    if unprofitable:
        st.warning(f"Negative contribution for the selected dates: {', '.join(unprofitable)}.")
    chart["rto_rate"] *= 100
    st.dataframe(chart, hide_index=True, column_config={
        "channel": "Channel",
        "roas": st.column_config.NumberColumn("ROAS", format="%.2f×"),
        "contribution_margin": st.column_config.NumberColumn("Contribution margin", format=INR),
        "net_revenue": st.column_config.NumberColumn("Net revenue", format=INR),
        "ad_spend": st.column_config.NumberColumn("Ad spend", format=INR),
        "cogs": st.column_config.NumberColumn("Cost of goods sold", format=INR),
        "fees": st.column_config.NumberColumn("Order fees", format=INR),
        "rto_rate": st.column_config.NumberColumn("RTO rate", format="%.1f%%"),
    })


def forecast_page() -> None:
    st.header("Forecast")
    command = "python -m nextmove.forecast.backtest"
    forecasts = artifact("forecasts.csv", command, ("origin", "date"))
    scores = artifact("backtest_results.csv", command)
    channel = st.selectbox("Sales channel", CHANNEL_NAMES, format_func=CHANNEL_NAMES.get)
    period = st.radio(
        "Forecast window", ["14 days after dataset end", "Latest backtest fold"], horizontal=True
    )
    window = "holdout" if period == "Latest backtest fold" else "forward"
    rows = forecasts.loc[(forecasts["channel"] == channel) & (forecasts["window"] == window)]
    chart = rows.pivot(index="date", columns="model", values="prediction")
    if window == "holdout":
        chart["actual"] = rows.groupby("date")["actual"].first()
    st.caption(f"Forecast origin {rows['origin'].min():%d %b %Y} · synthetic dataset")
    st.line_chart(chart.rename(columns=MODEL_NAMES), y_label="Net revenue (₹)", x_label="Date")
    st.subheader("Backtest error across eight origins")
    results = scores.loc[scores["channel"] == channel, ["model", "mape_pct", "wape_pct"]].copy()
    results["model"] = results["model"].map(MODEL_NAMES)
    st.dataframe(results, hide_index=True, column_config={
        "model": "Model",
        "mape_pct": st.column_config.NumberColumn("MAPE", format="%.2f%%"),
        "wape_pct": st.column_config.NumberColumn("WAPE", format="%.2f%%"),
    })
    st.caption("MAPE averages daily percentage errors. WAPE measures the absolute miss per ₹100 "
               "of actual revenue. The evaluated folds follow the festive window.")


def alerts_page() -> None:
    st.header("Alerts")
    truth = artifact("anomalies_truth.csv", "python -m data.generate", ("date",))
    detected = artifact("detected_anomalies.csv", "python -m nextmove.anomalies", ("date",))
    versions = detected.get("detector_version", pd.Series(dtype=str)).dropna().unique()
    version_label = ", ".join(sorted(versions)) if len(versions) else "Unavailable in this CSV"
    st.caption(f"Detector version · {version_label}")
    comparison = alert_comparison(detected.drop(columns=["detector_version"], errors="ignore"), truth)
    matches = comparison["match"].eq("both").sum()
    columns = st.columns(3, border=True)
    columns[0].metric("Detected alerts", len(detected))
    columns[1].metric("Labelled anomalies", len(truth))
    columns[2].metric("Exact matches", int(matches))
    st.caption("Alerts match labels on date, channel and metric. V2 adjusts the expected volume "
               "for scheduled promotions before scoring deviations.")
    comparison["match"] = comparison["match"].map({
        "both": "Detected and labelled", "left_only": "Labelled only", "right_only": "Detected only"
    })
    st.dataframe(comparison, hide_index=True, column_config={
        "date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
        "channel": "Channel", "metric": "Metric", "match": "Result", "label": "Injected label",
        "z_score": st.column_config.NumberColumn("Residual z-score", format="%.2f"),
        "baseline": st.column_config.NumberColumn("Label baseline", format="%.0f"),
        "observed_label": st.column_config.NumberColumn("Label observed", format="%.0f"),
        "expected": st.column_config.NumberColumn("Detector expected", format="%.0f"),
        "observed_detected": st.column_config.NumberColumn("Detector observed", format="%.0f"),
    })


def planner_page(path: Path) -> None:
    st.header("Budget planner")
    st.caption("Move weekly spend between two channels. The starting budgets are each channel's "
               "historical median weekly spend.")
    try:
        curves = curves_for(path, path.stat().st_mtime_ns)
    except ValueError as error:
        st.info(str(error))
        return
    if len(curves) < 2:
        st.info("At least two fitted channels are needed for a transfer.")
        return
    left, right = st.columns(2)
    source = left.selectbox("Move from", list(curves), format_func=CHANNEL_NAMES.get)
    destination = right.selectbox("Move to", [key for key in curves if key != source],
                                  format_func=CHANNEL_NAMES.get)
    share = st.slider("Share of source budget to move (%)", 0, 100, 10)
    amount = curves[source].baseline_spend * share / 100
    scenario = budget_shift(curves, source, destination, amount)
    columns = st.columns(3, border=True)
    columns[0].metric("Budget moved", money(amount))
    columns[1].metric("Projected revenue change", money(scenario["revenue_change"].sum()))
    columns[2].metric("Projected contribution change", money(scenario["contribution_change"].sum()))
    st.dataframe(scenario, hide_index=True, column_config={
        "channel": "Channel",
        "baseline_spend": st.column_config.NumberColumn("Starting spend", format=INR),
        "proposed_spend": st.column_config.NumberColumn("Proposed spend", format=INR),
        "revenue_change": st.column_config.NumberColumn("Revenue change", format=INR),
        "contribution_change": st.column_config.NumberColumn("Contribution change", format=INR),
        "outside_history": "Outside historic range",
    })
    if scenario["outside_history"].any():
        st.warning("At least one proposed budget falls outside its historical spend range.")
    st.info(scenario.attrs["model_limits"])


def next_moves_page() -> None:
    st.header("Next moves")
    st.caption("These are estimates from historical, synthetic data.")
    records = artifact("recommendations.csv", "python -m nextmove.recommendations",
                       dtype={"entity": str})
    if records.empty:
        st.info("No recommendations met the evidence requirements.")
        return
    left, right = st.columns(2)
    types = left.multiselect("Recommendation types", sorted(records.type.unique()))
    entities = right.multiselect("Entities", sorted(records.entity.astype(str).unique()))
    rows = records.sort_values("priority_rank")
    if types:
        rows = rows.loc[rows.type.isin(types)]
    if entities:
        rows = rows.loc[rows.entity.astype(str).isin(entities)]
    if rows.empty:
        st.info("No recommendations match these filters.")
        return
    st.dataframe(rows[[
        "priority_rank", "type", "entity", "action", "impact_base", "confidence",
    ]], hide_index=True, column_config={
        "priority_rank": "Rank",
        "impact_base": st.column_config.NumberColumn("Four-week base impact", format=INR),
    })
    for row in rows.itertuples(index=False):
        with st.expander(f"{row.priority_rank}. {row.action}"):
            st.dataframe(pd.DataFrame(json.loads(row.evidence)), hide_index=True)
            if row.type == "anomaly_follow_up":
                st.caption("Alert keys (channel, metric, date)")
                st.write(", ".join(json.loads(row.alert_keys)))
            if pd.notna(row.impact_base):
                st.write("Four-week low / base / high",
                         " / ".join(map(money, (row.impact_low, row.impact_base, row.impact_high))))
            st.write("**Method**", row.impact_method)
            st.write("**Assumptions**", row.assumptions)
            st.write("**Confidence**", row.confidence, row.confidence_reason)
            st.write("**Caveats**", row.caveats)


def main() -> None:
    st.set_page_config(page_title="NextMove Commerce", page_icon="📊", layout="wide")
    path = prepare_database(DATA)
    st.sidebar.title("NextMove Commerce")
    page = st.sidebar.radio(
        "Pages", ["Overview", "Channel profit", "Forecast", "Alerts", "Budget planner", "Next moves"]
    )
    st.sidebar.subheader("About this data")
    st.sidebar.caption("All data is synthetic. The dashboard illustrates an Indian e-commerce "
                       "business using simulated orders, traffic and advertising.")
    if page == "Forecast":
        forecast_page()
    elif page == "Alerts":
        alerts_page()
    elif page == "Budget planner":
        planner_page(path)
    elif page == "Next moves":
        next_moves_page()
    else:
        modified = path.stat().st_mtime_ns
        daily = history(path, modified)
        (start, end), channels = filters(daily)
        profit = profit_range(path, modified, start, end)
        profit = profit.loc[profit["channel"].isin(channels)]
        if profit.empty:
            st.info("No order or spend activity for the selected filters.")
            return
        if page == "Overview":
            relevant = daily.loc[daily["date"].between(start, end) & daily["channel"].isin(channels)]
            overview(profit, relevant)
        else:
            channel_profit_page(profit)


if __name__ == "__main__":
    main()
