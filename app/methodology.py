"""Plain-English definitions for the dashboard's existing calculations."""

import streamlit as st

# Keep these descriptions aligned with AGENTS.md and the named SQL views or modules.
METRICS = {
    "Net revenue": "Delivered order items only. Multiply quantity by selling price and add the results.",
    "Ad spend": "Add recorded advertising spend for the selected dates and channels.",
    "Blended ROAS": "Divide delivered net revenue by ad spend for the same selection.",
    "Cost of goods sold": "Multiply quantity by unit cost for delivered order items and add the results.",
    "Order fees": "Add commission, shipping and other fees across all order statuses, including returns and RTO.",
    "Contribution margin": "Subtract cost of goods sold, order fees and ad spend from net revenue.",
    "RTO rate": "Divide orders marked return to origin by all orders in the selected channel and date range.",
    "Forecast revenue": (
        "The models predict delivered net revenue. The weekday baselines use the last matching "
        "weekday or the mean of four matching weekdays. Each backtest fit uses history before its origin."
    ),
    "MAPE": "Average the absolute percentage errors across forecast rows with non-zero actual revenue.",
    "WAPE": "Divide total absolute forecast error by total absolute actual revenue across scored rows.",
    "Orders": "Count all orders on the day, including cancelled, returned and return-to-origin orders.",
    "Sessions": "Use the recorded session count for each channel and day.",
    "Detected alerts": "Count the rows in the detector output.",
    "Labelled anomalies": "Count the rows in the injected anomaly labels.",
    "Exact matches": "Count alerts that share the same date, channel and metric as a label.",
    "Residual z-score": (
        "V2 compares the relative difference between observed and expected volume with earlier "
        "ordinary-day differences, using their median and scaled median absolute deviation."
    ),
    "Label baseline": "Read the value before the synthetic injection from the anomaly label.",
    "Label observed": "Read the injected observation from the anomaly label.",
    "Detector expected": (
        "Average four earlier ordinary matching weekdays and apply the calendar multiplier "
        "on a scheduled promotion day."
    ),
    "Detector observed": "Read the recorded order count, session count or ad spend for that day.",
    "Starting spend": "Use the median weekly ad spend recorded for each selected channel.",
    "Budget moved": "Multiply the source channel's starting spend by the selected share.",
    "Proposed spend": "Subtract the transfer from the source channel and add it to the destination.",
    "Projected revenue change": "Compare fitted weekly revenue at the proposed spend with fitted revenue at starting spend.",
    "Projected contribution change": (
        "Apply the historical contribution share before advertising to the fitted revenue change "
        "and subtract the change in ad spend."
    ),
    "Outside historic range": "Flag proposed spend outside the minimum and maximum observed weekly spend.",
    "Four-week impact": "Read the low, base and high estimates and their calculation from each recommendation.",
    "Placed orders": "Count orders of all statuses across the qualifying historical weeks.",
    "Inventory days of cover at snapshot": "Divide stock on hand by average daily delivered units over the prior 28 days.",
    "Delivered orders": "Count delivered orders that contain the SKU.",
    "Median weekly contribution": "Take the median of weekly SKU revenue less COGS and allocated fees.",
    "Median weekly cluster COD RTO rate": "Find the median of weekly RTO shares among COD orders in the pincode cluster.",
    "Median weekly overall COD RTO rate": "Find the median of weekly RTO shares among all COD orders.",
    "Median weekly excess RTO rate": "Take the median of the weekly cluster-minus-overall COD RTO rate differences.",
    "Cluster COD orders": "Count cash-on-delivery orders in the pincode cluster.",
    "Candidate weekly transfer": "Use the proposed transfer within the observed spend ranges of both channels.",
    "Median weekly contribution change": "Take the median contribution change across comparable weeks.",
    "Shared historical weeks": "Count weekly observations shared by the source and destination channels.",
    "Alerts in incident": "Count detections grouped into the incident by channel, direction and date proximity.",
    "Observed orders": "Use the all-status order count on the alert day.",
    "Observed sessions": "Use recorded sessions on the alert day.",
    "Observed ad_spend": "Use recorded ad spend on the alert day.",
    "Expected orders": "Use the detector's expected order count for that day.",
    "Expected sessions": "Use the detector's expected session count for that day.",
    "Expected ad_spend": "Use the detector's expected ad spend for that day.",
}

GROUPS = {
    "overview": ("Net revenue", "Ad spend", "Blended ROAS", "Contribution margin"),
    "weekly": ("Net revenue", "Contribution margin"),
    "daily": ("Net revenue",),
    "profit": ("Blended ROAS", "Net revenue", "Ad spend", "Cost of goods sold",
               "Order fees", "Contribution margin", "RTO rate"),
    "forecast": ("Forecast revenue", "Net revenue"),
    "backtest": ("MAPE", "WAPE"),
    "alerts": ("Detected alerts", "Labelled anomalies", "Exact matches", "Orders", "Sessions",
               "Ad spend", "Residual z-score", "Label baseline", "Label observed",
               "Detector expected", "Detector observed"),
    "budget": ("Budget moved", "Starting spend", "Proposed spend", "Projected revenue change",
               "Projected contribution change", "Outside historic range"),
    "recommendations": ("Four-week impact",),
}
SOURCES = {
    "overview": "AGENTS.md and sql/schema.sql · v_order_net_revenue, v_weekly_roas",
    "weekly": "sql/schema.sql · v_weekly_roas",
    "daily": "sql/schema.sql · v_daily_net_revenue",
    "profit": "AGENTS.md, sql/schema.sql and nextmove.kpis.channel_profit",
    "forecast": "sql/schema.sql · v_daily_net_revenue and nextmove/forecast",
    "backtest": "docs/results.md and nextmove/forecast/backtest.py",
    "alerts": "nextmove/anomalies and docs/results.md",
    "budget": "sql/schema.sql · v_weekly_roas and nextmove/budget",
    "recommendations": "docs/recommendations.md and nextmove/recommendations",
}


def methodology(group: str) -> None:
    with st.expander("Methodology", expanded=False):
        for metric in GROUPS[group]:
            st.markdown(f"**{metric}** · {METRICS[metric]}")
        st.caption(SOURCES[group])
