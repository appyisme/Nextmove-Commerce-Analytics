import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest

from nextmove.forecast import backtest
from nextmove.forecast.models import (
    prophet_forecast,
    same_weekday_four_week_average,
    same_weekday_last_week,
    xgboost_features,
    xgboost_forecast,
)
from nextmove.kpis import daily_net_revenue


def test_baselines_repeat_pre_origin_weekdays():
    dates = pd.date_range("2025-01-01", periods=42)
    revenue = pd.Series(range(42), index=dates)
    origin = dates[28]
    last_week = same_weekday_last_week(revenue, origin)
    four_weeks = same_weekday_four_week_average(revenue, origin)
    pd.testing.assert_index_equal(last_week.index, dates[28:])
    pd.testing.assert_index_equal(four_weeks.index, dates[28:])
    assert last_week.tolist() == list(range(21, 28)) * 2
    assert four_weeks.tolist() == [10.5 + day for day in range(7)] * 2


def test_xgboost_lags_and_rolling_mean_use_only_pre_origin_values():
    dates = pd.date_range("2025-09-11", periods=42)
    revenue = pd.Series(range(42), index=dates, dtype=float)
    origin = dates[28]
    features = xgboost_features(revenue, origin)
    revenue.loc[origin:] = 1_000_000

    pd.testing.assert_frame_equal(features, xgboost_features(revenue, origin))
    pd.testing.assert_frame_equal(features, xgboost_features(revenue.loc[:dates[27]], origin))
    assert features["lag_7"].iloc[:7].tolist() == list(range(21, 28))
    assert features["lag_7"].iloc[7:].isna().all()
    assert features["lag_14"].tolist() == list(range(14, 28))
    assert features["lag_28"].tolist() == list(range(14))
    assert features["rolling_7_mean"].tolist() == [24] * 14
    assert features["festive"].tolist() == [0] + [1] * 13


@pytest.mark.parametrize("forecast", [prophet_forecast, xgboost_forecast])
def test_fitted_model_forecasts_constant_revenue(forecast):
    dates = pd.date_range("2025-01-01", periods=70)
    revenue = pd.Series(100.0, index=dates)
    origin = dates[56]
    revenue.loc[origin:] = 5_000

    result = forecast(revenue, origin)
    pd.testing.assert_index_equal(result.index, dates[56:])
    assert result.tolist() == pytest.approx([100] * 14, abs=0.01)


def test_backtest_folds_keep_history_and_targets_in_time_order(monkeypatch):
    schema = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"
    dates = pd.date_range("2025-01-01", "2025-05-01")
    order_rows = [
        (f"{channel}-{index}", channel, day.date().isoformat(), "COD",
         "RETURNED" if index == 0 else "DELIVERED")
        for channel in backtest.CHANNELS
        for index, day in enumerate(dates)
    ]
    calls = []

    def record_forecast(history, origin, horizon):
        calls.append(origin)
        assert history.index[0] == dates[0]
        assert history.index[-1] == origin - pd.Timedelta(days=1)
        return pd.Series(100, index=pd.date_range(origin, periods=horizon))

    monkeypatch.setattr(backtest, "MODELS", {"test_model": record_forecast})
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(schema.read_text(encoding="utf-8"))
        db.execute("INSERT INTO products VALUES ('A', 'Synthetic A', NULL, 30, 100)")
        db.executemany("""
            INSERT INTO orders (order_id, channel, order_date, payment_mode, status)
            VALUES (?, ?, ?, ?, ?)
        """, order_rows)
        db.executemany("INSERT INTO order_items VALUES (?, 'A', 1, 100)",
                       [(row[0],) for row in order_rows])
        daily = daily_net_revenue(db)
        assert daily.iloc[:3]["net_revenue"].tolist() == [0, 0, 0]
        assert daily.iloc[3:6]["net_revenue"].tolist() == [100, 100, 100]
        predictions = backtest.run_backtest(db)

    origins = pd.date_range("2025-02-28", "2025-04-18", freq="7D")
    assert calls == [origin for origin in origins for _ in backtest.CHANNELS]
    assert len(predictions) == 8 * 14 * 3
    for (origin, _), fold in predictions.groupby(["origin", "channel"], sort=False):
        assert fold["date"].tolist() == pd.date_range(origin, periods=14).tolist()
        assert fold["actual"].tolist() == [100] * 14
    assert predictions["date"].max() == dates[-1]


def test_error_summary_pools_rows_and_handles_zero_actuals():
    forecasts = pd.DataFrame({
        "model": ["test_model"] * 4,
        "channel": ["website", "website", "amazon", "flipkart"],
        "actual": [0, 100, 200, 0],
        "prediction": [10, 80, 180, 0],
    })
    scores = backtest.summarise(forecasts).set_index("channel")
    assert scores.loc["website", "mape_pct"] == 20
    assert scores.loc["website", "wape_pct"] == 30
    assert pd.isna(scores.loc["flipkart", "mape_pct"])
    assert pd.isna(scores.loc["flipkart", "wape_pct"])
    assert scores.loc["overall", "mape_pct"] == 15
    assert scores.loc["overall", "wape_pct"] == pytest.approx(100 * 50 / 300)
