from datetime import date
from pathlib import Path
from shutil import copyfile

from streamlit.testing.v1 import AppTest

from app import main as dashboard


def _render_dashboard():
    from app.main import main

    main()


def test_dashboard_bootstraps_database_and_renders_all_pages(tmp_path, monkeypatch):
    artifacts = Path(__file__).resolve().parents[1] / "data"
    for filename in ("forecasts.csv", "backtest_results.csv", "detected_anomalies.csv",
                     "recommendations.csv"):
        copyfile(artifacts / filename, tmp_path / filename)
    monkeypatch.setattr(dashboard, "DATA", tmp_path)
    app = AppTest.from_function(_render_dashboard, default_timeout=45).run()

    assert not app.exception
    assert (tmp_path / "nextmove.db").is_file()
    assert [metric.label for metric in app.metric] == [
        "Net revenue", "Ad spend", "Blended ROAS", "Contribution margin",
    ]
    total_revenue = app.metric[0].value
    single_day = date(2025, 1, 15)
    app.sidebar.date_input[0].set_value((single_day, single_day))
    app.sidebar.multiselect[0].set_value(["website"]).run()
    assert not app.exception
    assert app.metric[0].value not in ("₹0", total_revenue)

    for page in ("Channel profit", "Forecast", "Alerts", "Budget planner"):
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception
        assert app.header[0].value == page
        assert not app.error
        assert len(app.dataframe) == 1
        if page == "Forecast":
            app.main.radio[0].set_value("Latest backtest fold").run()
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
    assert all("Restock" in row.label for row in app.expander)
