import pandas as pd

from nextmove.anomalies import alert_comparison, detect_alerts


def test_detector_flags_spike_without_using_later_observations():
    dates = pd.date_range("2025-01-01", periods=70)
    values = [100 + 10 * day.day_of_week + (index % 3) for index, day in enumerate(dates)]
    spike = dates[60]
    values[60] = 500
    metrics = pd.DataFrame({
        "date": dates, "channel": "website", "metric": "orders", "value": values,
    })
    detected = detect_alerts(metrics)
    assert detected["date"].tolist() == [spike]
    assert detected.iloc[0]["expected"] == sum(values[60 - lag] for lag in (7, 14, 21, 28)) / 4
    pd.testing.assert_frame_equal(detected, detect_alerts(metrics.iloc[:61]))
    truth = pd.DataFrame({"date": [spike, dates[-1]], "channel": "website", "metric": "orders"})
    assert alert_comparison(detected, truth)["match"].tolist() == ["both", "left_only"]
