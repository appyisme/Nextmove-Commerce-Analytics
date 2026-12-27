"""Consistent Altair charts for the commerce dashboard."""

import altair as alt
import pandas as pd
import streamlit as st

CHANNEL_NAMES = {"website": "Website", "amazon": "Amazon", "flipkart": "Flipkart"}
CHANNEL_COLOURS = ["#343b76", "#986200", "#235e59"]
SERIES_COLOURS = ["#343b76", "#a44535", "#235e59", "#986200", "#666273"]
RUPEE_TICKS = (
    "abs(datum.value) >= 10000000 ? format(datum.value / 10000000, '.2~f') + ' cr' : "
    "abs(datum.value) >= 100000 ? format(datum.value / 100000, '.2~f') + ' lakh' : "
    "format(datum.value, ',.0f')"
)


def _render(chart: alt.Chart) -> None:
    themed = (
        chart.properties(height=255)
        .configure_view(stroke=None)
        .configure(background="transparent", font="DM Sans")
        .configure_axis(
            domain=False, ticks=False, gridColor="#e2d9ca", labelColor="#57536a",
            titleColor="#22233e", labelPadding=7, titlePadding=12, labelFontSize=11,
        )
        .configure_axisX(grid=False)
        .configure_legend(orient="bottom", labelColor="#22233e", labelFontSize=11, columns=2)
    )
    st.altair_chart(themed, theme=None, width="stretch")


def trend(
    data: pd.DataFrame, *, value: str, series: str, title: str, order: list[str],
    channel_palette: bool = False,
) -> None:
    series_domain = list(CHANNEL_NAMES.values()) if channel_palette else order
    colours = CHANNEL_COLOURS if channel_palette else SERIES_COLOURS[:len(order)]
    chart = alt.Chart(data).mark_line(strokeWidth=2, point=len(data) <= 12).encode(
        x=alt.X("date:T", title="Date", axis=alt.Axis(format="%d %b", tickCount=5)),
        y=alt.Y(f"{value}:Q", title=title, axis=alt.Axis(labelExpr=RUPEE_TICKS)),
        color=alt.Color(f"{series}:N", title=None, sort=order,
                        scale=alt.Scale(domain=series_domain, range=colours)),
        tooltip=[
            alt.Tooltip("date:T", title="Date", format="%d %b %Y"),
            alt.Tooltip(f"{series}:N", title="Series"),
            alt.Tooltip("display_value:N", title=title),
        ],
    )
    if not channel_palette:
        chart = chart.encode(strokeDash=alt.StrokeDash(f"{series}:N", legend=None, sort=order))
    _render(chart)


def channel_bars(data: pd.DataFrame, value: str, title: str) -> None:
    channels = list(CHANNEL_NAMES.values())
    _render(alt.Chart(data).mark_bar(size=34).encode(
        x=alt.X("channel:N", title="Channel", sort=channels, axis=alt.Axis(labelAngle=0)),
        y=alt.Y(f"{value}:Q", title=title, scale=alt.Scale(zero=True),
                axis=alt.Axis(labelExpr=RUPEE_TICKS if "₹)" in title else alt.Undefined)),
        color=alt.Color("channel:N", legend=None,
                        scale=alt.Scale(domain=channels, range=CHANNEL_COLOURS)),
        tooltip=[alt.Tooltip("channel:N", title="Channel"),
                 alt.Tooltip("display_value:N", title=title)],
    ))


def category_bars(data: pd.DataFrame, label: str, value: str, title: str, *, ordered=False) -> None:
    _render(alt.Chart(data).mark_bar(color=CHANNEL_COLOURS[0]).encode(
        y=alt.Y(f"{label}:N", title=None, sort="ascending" if ordered else "-x"),
        x=alt.X(f"{value}:Q", title=title),
        tooltip=[alt.Tooltip(f"{label}:N"), alt.Tooltip("display_value:N", title=title)],
    ))
