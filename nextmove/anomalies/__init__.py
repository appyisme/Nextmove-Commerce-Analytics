"""Daily seasonal residual anomaly detection."""

import pandas as pd


def detect_alerts(metrics: pd.DataFrame, threshold: float = 4.0) -> pd.DataFrame:
    """Score residuals against earlier residuals after removing weekday seasonality."""
    alerts = []
    for (channel, metric), rows in metrics.groupby(["channel", "metric"]):
        observed = rows.set_index("date")["value"].sort_index().asfreq("D")
        expected = observed.shift(7).groupby(observed.index.day_of_week).transform(
            lambda weekday: weekday.rolling(4).mean()
        )
        residual = observed - expected
        previous = residual.shift().rolling(56, min_periods=14)
        spread = previous.std()
        score = (residual - previous.mean()) / spread.where(spread.gt(0))
        detected = pd.DataFrame({"observed": observed, "expected": expected, "z_score": score})
        detected = detected.loc[score.abs().ge(threshold)].rename_axis("date").reset_index()
        alerts.append(detected.assign(channel=channel, metric=metric))
    columns = ["date", "channel", "metric", "observed", "expected", "z_score"]
    if not alerts:
        return pd.DataFrame(columns=columns)
    return pd.concat(alerts)[columns].sort_values(["date", "channel", "metric"])


def alert_comparison(detected: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    """Match alerts and labels on exact date, channel and metric."""
    return truth.merge(
        detected, on=["date", "channel", "metric"], how="outer",
        suffixes=("_label", "_detected"), indicator="match",
    ).sort_values(["date", "channel", "metric"])
