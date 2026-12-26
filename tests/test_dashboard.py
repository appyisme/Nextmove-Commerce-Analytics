import json
from datetime import date
from io import StringIO
from pathlib import Path
from shutil import copyfile
from xml.etree import ElementTree

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from app import components
from app import main as dashboard
from app.components import date_label, indian_number, money, percent
from app.methodology import GROUPS, METRICS


def _render_dashboard():
    from app.main import main

    main()


def _displayed_table(app, caption):
    body, = [entry.body for entry in app.get("html") if f'aria-label="{caption}"' in entry.body]
    table = ElementTree.fromstring(body)
    headers = [node.text for node in table.findall("thead/tr/th")]
    return pd.DataFrame([
        [cell.find("span[@class='table-cell-value']").text or "" for cell in row]
        for row in table.findall("tbody/tr")
    ], columns=headers)


def _assert_download(app, downloads, caption, slug):
    artifact = downloads[f"Download {caption.lower()} CSV"]
    assert artifact["file_name"].startswith(f"{slug}-")
    date.fromisoformat(artifact["file_name"].removeprefix(f"{slug}-").removesuffix(".csv"))
    exported = pd.read_csv(StringIO(artifact["data"].decode("utf-8-sig")),
                           dtype=str, keep_default_na=False)
    pd.testing.assert_frame_equal(exported, _displayed_table(app, caption))
    return exported


def test_dashboard_bootstraps_database_and_renders_all_pages(tmp_path, monkeypatch):
    artifacts = Path(__file__).resolve().parents[1] / "data"
    for filename in ("forecasts.csv", "backtest_results.csv", "detected_anomalies.csv",
                     "recommendations.csv", "anomalies_truth.csv"):
        copyfile(artifacts / filename, tmp_path / filename)
    existing_labels = (tmp_path / "anomalies_truth.csv").read_bytes()
    downloads = {}
    button = components.st.download_button

    def capture(label, data, **kwargs):
        downloads[label] = {"data": data, **kwargs}
        return button(label, data, **kwargs)

    monkeypatch.setattr(components.st, "download_button", capture)
    monkeypatch.setattr(dashboard, "DATA", tmp_path)
    app = AppTest.from_function(_render_dashboard, default_timeout=45).run()

    assert not app.exception
    assert (tmp_path / "nextmove.db").is_file()
    assert (tmp_path / "anomalies_truth.csv").read_bytes() == existing_labels
    assert app.header[0].value == "How to read this app"
    assert any(item.value == f"Version · {dashboard.VERSION_FILE.read_text().strip()}"
               for item in app.caption)
    app.sidebar.radio[0].set_value("Overview").run()
    assert not app.exception
    assert [metric.label for metric in app.metric] == [
        "Net revenue", "Ad spend", "Blended ROAS", "Contribution margin",
    ]
    total_revenue = app.metric[0].value
    single_day = date(2025, 1, 15)
    app.main.date_input[0].set_value((single_day, single_day))
    app.main.multiselect[0].set_value(["website"]).run()
    assert not app.exception
    assert app.metric[0].value not in ("₹0", total_revenue)

    for page in ("Channel profit", "Forecast", "Alerts", "Budget planner"):
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception
        assert app.header[0].value == page
        assert not app.error
        assert any('class="dashboard-table"' in item.body for item in app.get("html"))
        assert any(item.label == "Methodology" for item in app.expander)
        if page == "Channel profit":
            app.main.multiselect[0].set_value(["website"]).run()
            app.main.date_input[0].set_value((single_day, single_day)).run()
            assert not app.exception
            exported = _assert_download(app, downloads, "Channel profit", "channel-profit")
            assert exported.Channel.tolist() == ["Website"]
        if page == "Forecast":
            app.main.radio[0].set_value("14 days after dataset end").run()
            assert not app.exception
        if page == "Alerts":
            assert any(item.value == "Detector version · v2" for item in app.caption)
            metrics = {item.label: item.value for item in app.metric}
            assert metrics == {
                "Detected alerts": "7",
                "Labelled anomalies": "5",
                "Exact matches": "5",
            }

    app.slider[0].set_value(0).run()
    assert not app.exception
    assert app.metric[1].value == "₹0"
    assert app.metric[2].value == "₹0"

    app.sidebar.radio[0].set_value("Next moves").run()
    assert not app.exception
    assert app.header[0].value == "Next moves"
    assert app.expander
    app.main.multiselect[0].set_value(["restock_risk"]).run()
    assert not app.exception
    assert all("Restock" in row.label for row in app.expander if row.label != "Methodology")
    assert _assert_download(app, downloads, "Recommendations", "next-moves").Action.str.contains(
        "Restock"
    ).all()
    assert any("All data is synthetic. See docs/data-notes.md." in element.body
               for element in app.get("html"))
    app.sidebar.radio[0].set_value("Real data").run()
    assert not app.exception
    assert app.header[0].value == "Real data"
    assert any("Real public dataset (Olist, Brazil, BRL)" in element.body
               for element in app.get("html"))
    assert all("₹" not in element.body for element in app.get("html"))


@pytest.mark.parametrize(("amount", "compact", "expected"), [
    (1234567, False, "₹12,34,567"),
    (1234567, True, "₹12.35 lakh"),
    (123456789, True, "₹12.35 crore"),
    (-1234567, False, "−₹12,34,567"),
    (-1234567, True, "−₹12.35 lakh"),
    (0, True, "₹0"),
])
def test_currency_format(amount, compact, expected):
    assert money(amount, compact=compact) == expected


def test_other_display_formats():
    assert indian_number(1234567.25, 2) == "12,34,567.25"
    assert percent(12.34) == "12.3%"
    assert date_label(date(2026, 12, 12)) == "12 Dec 2026"


def test_missing_dashboard_sources_render_empty_states(tmp_path, monkeypatch):
    (tmp_path / "nextmove.db").touch()
    monkeypatch.setattr(dashboard, "DATA", tmp_path)
    app = AppTest.from_function(_render_dashboard).run()
    app.sidebar.radio[0].set_value("Overview").run()
    assert not app.exception
    assert any("required table" in element.body for element in app.get("html"))
    app.sidebar.radio[0].set_value("Forecast").run()
    assert not app.exception
    assert any("forecasts.csv is missing" in element.body for element in app.get("html"))


def test_dashboard_metric_methodology_covers_groups_and_recommendation_evidence():
    displayed_metrics = {
        "Net revenue", "Ad spend", "Blended ROAS", "Contribution margin", "RTO rate",
        "Cost of goods sold", "Order fees", "Forecast revenue", "MAPE", "WAPE", "Orders",
        "Sessions", "Detected alerts", "Labelled anomalies", "Exact matches", "Residual z-score",
        "Label baseline", "Label observed", "Detector expected", "Detector observed", "Budget moved",
        "Starting spend", "Proposed spend", "Projected revenue change", "Projected contribution change",
        "Outside historic range", "Four-week impact",
    }
    assert displayed_metrics <= {name for metrics in GROUPS.values() for name in metrics}
    recommendations = pd.read_csv(Path(__file__).resolve().parents[1] / "data/recommendations.csv")
    evidence_metrics = {
        item["metric"] for cell in recommendations.evidence for item in json.loads(cell)
    }
    assert all(METRICS.get(name) for name in displayed_metrics | evidence_metrics)
