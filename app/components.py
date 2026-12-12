"""Dashboard typography, presentation formatting and reusable components."""

from html import escape
from numbers import Real

import pandas as pd
import streamlit as st


def indian_number(value: float, decimals: int = 0) -> str:
    if pd.isna(value):
        return "—"
    whole, dot, fraction = f"{abs(value):.{decimals}f}".partition(".")
    lead, tail = whole[:-3], whole[-3:]
    groups = [lead[max(0, end - 2):end] for end in range(len(lead), 0, -2)]
    grouped = ",".join([*reversed(groups), tail])
    sign = "−" if value < 0 and float(whole + dot + fraction) else ""
    return f"{sign}{grouped}{dot}{fraction}"


def money(value: float, *, compact: bool = False) -> str:
    if pd.isna(value):
        return "—"
    if compact:
        for unit, scale in (("crore", 10_000_000), ("lakh", 100_000)):
            if abs(value) >= scale:
                return f"{'−' if value < 0 else ''}₹{indian_number(abs(value) / scale, 2)} {unit}"
    rendered = indian_number(value)
    return f"−₹{rendered[1:]}" if rendered.startswith("−") else f"₹{rendered}"


def percent(value: float) -> str:
    return "—" if pd.isna(value) else f"{indian_number(value, 1)}%"


def date_label(value) -> str:
    return "—" if pd.isna(value) else f"{pd.Timestamp(value):%d %b %Y}"


def product_header() -> None:
    st.html(
        '<header class="product-header"><span class="product-name">NextMove Commerce</span>'
        '<span class="product-tagline">Turn ad, traffic and order data into your next best move.'
        '</span></header>'
    )


def page_header(title: str, subtitle: str) -> None:
    st.header(title)
    st.html(f'<p class="page-subtitle">{escape(subtitle)}</p>'
            '<div class="woven-divider" aria-hidden="true"></div>')


def kpi_card(column, label: str, value: str | int, *, delta=None, caption=None) -> None:
    with column.container(border=True):
        st.metric(label, value, delta=delta)
        if caption:
            st.caption(caption)


def section_heading(title: str) -> None:
    st.subheader(title)


def callout(title: str, message: str, *, warning: bool = False) -> None:
    kind = " warning" if warning else ""
    st.html(f'<aside class="dashboard-callout{kind}"><strong>{escape(title)}</strong>'
            f'<p>{escape(message)}</p></aside>')


def empty_state(message: str) -> None:
    st.html(f'<aside class="dashboard-empty"><strong>Data unavailable</strong>'
            f'<p>{escape(message)}</p></aside>')


def priority_badge(rank: int, entity: str, confidence: str) -> None:
    st.html(f'<span class="priority-badge">Priority {rank}</span> '
            f'{escape(entity)} · {escape(confidence.capitalize())} confidence')


def data_footer() -> None:
    st.html('<footer class="data-footer">All data is synthetic. See docs/data-notes.md.</footer>')


def evidence_value(value) -> str:
    return indian_number(value, 2) if isinstance(value, Real) else str(value)
