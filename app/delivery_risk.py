"""Read-only view of the frozen Olist delivery-risk experiment."""

import altair as alt
import pandas as pd
import streamlit as st

from app.charts import SERIES_COLOURS, _render
from app.components import callout, empty_state, responsive_table, section_heading

METRICS = {"pr_auc": "PR-AUC", "roc_auc": "ROC-AUC", "precision": "Precision",
           "recall": "Recall", "brier": "Brier score"}


@st.cache_data
def _read(path, modified):
    return pd.read_csv(path)


def _threshold(value):
    return "No alerts" if value > 1 else f"{value:.2%}"


def delivery_risk_page(path):
    callout("Real Olist public dataset", "Brazil · BRL. Results are from a historical test period.")
    try:
        rows = _read(path, path.stat().st_mtime_ns)
        summary = rows[rows.section.eq("test")]
        calibration = rows[rows.section.eq("calibration")]
        tradeoff = rows[rows.section.eq("tradeoff")].copy()
        if summary.empty or calibration.empty or tradeoff.empty:
            raise ValueError("Incomplete results")
        table = pd.DataFrame({"Model": summary.model, "Alert threshold": summary.threshold.map(_threshold)})
        for key, label in METRICS.items():
            table[label] = [f"{value:.3f} [{lo:.3f}, {hi:.3f}]" for value, lo, hi in
                            zip(summary[key], summary[f"{key}_low"], summary[f"{key}_high"])]
    except (OSError, ValueError, KeyError, AttributeError):
        empty_state("Published delivery-risk results are unavailable. Export the saved results with "
                    "python -m nextmove.delivery_risk.publish.")
        return

    section_heading("Holdout performance")
    selected = summary.loc[summary.selected.eq(True), "model"] if "selected" in summary else pd.Series()
    if not selected.empty:
        st.caption(f"Selected on validation · {selected.iloc[0]}")
    responsive_table(table, caption="Test metrics with 95% bootstrap intervals")
    st.caption("PR-AUC is average precision. Brier score measures probability error, where lower is better.")

    section_heading("Calibration")
    guide = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(
        color="#666273", strokeDash=[4, 4]
    ).encode(x=alt.X("x:Q", title="Mean predicted risk", axis=alt.Axis(format="%")),
             y=alt.Y("y:Q", title="Observed late rate", axis=alt.Axis(format="%")))
    curve = alt.Chart(calibration).mark_line(point=True).encode(
        x=alt.X("mean_prediction:Q", title="Mean predicted risk", axis=alt.Axis(format="%")),
        y=alt.Y("observed_rate:Q", title="Observed late rate", axis=alt.Axis(format="%")),
        color=alt.Color("model:N", title="Model", scale=alt.Scale(range=SERIES_COLOURS)),
        tooltip=["model:N", alt.Tooltip("orders:Q", format=",.0f"),
                 alt.Tooltip("mean_prediction:Q", format=".1%"), alt.Tooltip("observed_rate:Q", format=".1%")],
    )
    _render(guide + curve)
    st.caption("Dots show probability bands with at least 50 orders. The diagonal marks perfect calibration.")

    section_heading("Threshold and cost")
    tradeoff["Alert threshold"] = tradeoff.threshold.map(_threshold)
    tradeoff["Miss cost ÷ false-alarm cost"] = tradeoff.ratio.map(lambda ratio: f"{ratio:.2f}×")
    tradeoff["Illustrative cost"] = tradeoff.illustrative_cost.map(lambda value: f"R$ {value:,.2f}")
    responsive_table(tradeoff.rename(columns={"fp": "False alarms", "fn": "Missed late orders"})[
        ["Miss cost ÷ false-alarm cost", "Alert threshold", "False alarms", "Missed late orders", "Illustrative cost"]
    ], caption="Validation policies by assumed cost ratio")
    callout("Illustrative costs", "Costs illustrate how the alert threshold changes with assumptions. The review-score gap "
            "does not measure the cost of a late delivery or the savings from contacting a customer.")
    with st.expander("Model limitations"):
        st.markdown(
            "- Scored only on orders that were ultimately delivered and had usable delivery dates.\n"
            "- Checkout feature availability is assumed from the export. Original estimates and catalogue "
            "values are not versioned.\n"
            "- ZIP-prefix distances are approximate. State and monthly scores can be unstable for small groups.\n"
            "- Use for prioritising human review. Validate performance and the effects of outreach before "
            "using it operationally."
        )
