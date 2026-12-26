"""Query the Olist views and draw the upload-only dashboard page."""

import sqlite3
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import streamlit as st

from app.charts import category_bars
from app.components import (
    callout,
    empty_state,
    indian_number,
    kpi_card,
    money,
    percent,
    responsive_table,
)
from nextmove.connectors.base import ImportSummary, ValidationError
from nextmove.connectors.olist import FILES, OlistAdapter

DATA_NOTE = (
    "Real public dataset (Olist, Brazil, BRL). "
    "Ad spend, cost and COD are not available, so profit metrics are not shown."
)
VIEWS = {
    "kpis": ("v_olist_kpis", "orders"),
    "reviews": ("v_olist_reviews", "score"),
    "categories": ("v_olist_category_revenue", "net_revenue DESC, category"),
    "states": ("v_olist_state_revenue", "net_revenue DESC, state"),
}


def read_olist(path: Path) -> tuple[str, dict[str, pd.DataFrame]]:
    """Read only the Olist SQL views from an existing connector database."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT currency FROM dataset_metadata WHERE source = 'olist'").fetchone()
            if row != ("BRL",):
                raise ValidationError("This SQLite file has no BRL Olist dataset metadata.")
            results = {
                name: pd.read_sql_query(f"SELECT * FROM {view} ORDER BY {order}", db)
                for name, (view, order) in VIEWS.items()
            }
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        raise ValidationError("The Olist database or a required table or view is missing or unreadable.") from exc
    return row[0], results


def load_upload(files):
    names = [file.name for file in files]
    if len(names) != len(set(names)):
        raise ValidationError("Upload only one copy of each CSV filename.")
    with TemporaryDirectory(prefix="nextmove-olist-") as temporary:
        destination = Path(temporary) / "olist.db"
        summary = OlistAdapter().load({file.name: file.getvalue() for file in files}, destination)
        currency, metrics = read_olist(destination)
    return summary, currency, metrics


def import_summary(summary: ImportSummary) -> None:
    st.subheader("Import summary")
    orders = summary.rows_loaded["orders"]
    skipped = summary.rows_read["orders"] - orders
    st.write(f"{indian_number(orders)} orders loaded · {indian_number(skipped)} orders skipped")
    responsive_table(pd.DataFrame([
        {"CSV": FILES[table], "Rows read": count, "Rows loaded": summary.rows_loaded[table],
         "Rows skipped": count - summary.rows_loaded[table],
         "Skip reasons": "; ".join(f"{amount} {reason}"
                                   for reason, amount in summary.skipped.get(table, {}).items())}
        for table, count in summary.rows_read.items()
    ]), caption="Olist import summary")


def _breakdown(frame, label, value, title, formatter, *, currency=None) -> None:
    st.subheader(title)
    if frame.empty:
        empty_state(f"No observations are available for {title.lower()}.")
        return
    chart = frame.head(12).assign(display_value=lambda rows: rows[value].map(formatter))
    if len(frame) > len(chart):
        st.caption("The chart shows the leading 12 categories. The table includes every row.")
    value_label = f"Net revenue ({currency})" if currency else "Reviews"
    category_bars(chart, label, value, value_label, ordered=currency is None)
    shown = frame.assign(**{value: frame[value].map(formatter)})
    responsive_table(shown.rename(columns={label: label.capitalize(), value: value_label}), caption=title)


def show_metrics(currency: str, results: dict[str, pd.DataFrame]) -> None:
    values = results["kpis"].iloc[0]
    if values.orders == 0:
        empty_state("There are no eligible orders in this upload.")
        return
    brl = partial(money, currency=currency)
    st.subheader(f"Olist KPIs · {currency}")
    cards = (
        ("Orders", indian_number(values.orders)),
        ("Net revenue", brl(values.net_revenue)),
        ("Average order value", brl(values.aov)),
        ("Cancellation rate", percent(values.cancellation_rate * 100)),
        ("Average delivery time", f"{indian_number(values.delivery_days, 1)} days"
         if pd.notna(values.delivery_days) else "—"),
        ("Late-delivery rate", percent(values.late_delivery_rate * 100)
         if pd.notna(values.late_delivery_rate) else "—"),
        ("Repeat-purchase rate", percent(values.repeat_purchase_rate * 100)
         if pd.notna(values.repeat_purchase_rate) else "—"),
    )
    with st.container(key="kpis_olist"):
        for group in (cards[:4], cards[4:]):
            for column, (label, value) in zip(st.columns(len(group)), group, strict=True):
                kpi_card(column, label, value)
    st.caption("ROAS and contribution margin · unavailable")
    st.caption(f"Late-delivery sample · {indian_number(values.late_delivery_sample)} orders")
    with st.expander("Methodology"):
        st.write(
            "Orders count loaded deliveries and cancellations. Revenue excludes freight and "
            "counts delivered item sales. AOV uses delivered orders. Cancellation rate uses "
            "all loaded orders. Average delivery time uses elapsed days from purchase to delivery. "
            "Late delivery compares calendar dates among delivered orders with valid dates. "
            "Repeat purchase uses buyers with at least two delivered orders among delivered buyers."
        )
    _breakdown(results["reviews"], "score", "reviews", "Review score distribution", indian_number)
    _breakdown(results["categories"], "category", "net_revenue", "Revenue by product category", brl,
               currency=currency)
    _breakdown(results["states"], "state", "net_revenue", "Revenue by customer state", brl,
               currency=currency)


def real_data_page() -> None:
    callout("About this data", DATA_NOTE)
    with st.expander("Required CSV files"):
        for filename in FILES.values():
            st.text(filename)
    with st.form("olist_upload"):
        files = st.file_uploader("Olist CSV files", type=["csv"], accept_multiple_files=True)
        submitted = st.form_submit_button("Load Olist data")
    if submitted:
        st.session_state.pop("olist_import", None)
        try:
            with st.spinner("Validating and loading the Olist CSVs…"):
                st.session_state["olist_import"] = load_upload(files)
        except (ValidationError, OSError, sqlite3.Error) as exc:
            st.error(str(exc))
            return
    if "olist_import" in st.session_state:
        summary, currency, results = st.session_state["olist_import"]
        import_summary(summary)
        show_metrics(currency, results)
