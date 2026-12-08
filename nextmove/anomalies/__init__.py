"""Daily seasonal residual anomaly detection."""

import numpy as np
import pandas as pd

from nextmove.commerce_calendar import (
    PromoCalendar,
    expected_multiplier,
    is_festive,
    load_promo_calendar,
)

ALERT_COLUMNS = ["date", "channel", "metric", "observed", "expected", "z_score"]
ALERT_THRESHOLD = 4.0
MAD_NORMAL_SCALE = 1.4826


def robust_z_score(residual: pd.Series, festive: pd.Series) -> pd.Series:
    """Scale residuals by prior ordinary-day median absolute deviation."""
    previous = residual.mask(festive).shift().rolling(56, min_periods=14)
    centre = previous.median()
    mad = previous.apply(lambda rows: np.nanmedian(abs(rows - np.nanmedian(rows))), raw=True)
    return (residual - centre) / (MAD_NORMAL_SCALE * mad.where(mad.gt(0)))


def score_alert_metrics(
    metrics: pd.DataFrame, *, exclude_festive_history=True, calendar: PromoCalendar | None = None,
    version: str = "v2",
) -> pd.DataFrame:
    """Score every observation using only earlier data and the planned calendar."""
    if version not in {"v1", "v2"}:
        raise ValueError(f"Unknown detector version: {version}")
    if version == "v2" and not exclude_festive_history:
        raise ValueError("Unadjusted promotion history is only available for legacy v1 diagnostics.")
    calendar = load_promo_calendar() if calendar is None else calendar
    if version == "v2" and any(window.expected_multiplier is None for window in calendar):
        raise ValueError("V2 requires expected_multiplier for every promotion window.")
    scores = []
    for (channel, metric), rows in metrics.groupby(["channel", "metric"]):
        observed = rows.set_index("date")["value"].sort_index().asfreq("D")
        festive = pd.Series([is_festive(day.date(), calendar) for day in observed.index],
                            observed.index)
        training = observed.mask(festive) if exclude_festive_history else observed
        expected = training.groupby(observed.index.day_of_week).transform(
            lambda weekday: weekday.dropna().rolling(4).mean()
            .reindex(weekday.index).ffill().shift()
        )
        if version == "v2":
            uplift = pd.Series([expected_multiplier(day.date(), calendar)
                                for day in observed.index], observed.index)
            expected = expected * uplift
            relative_residual = (observed - expected) / expected.where(expected.gt(0))
            score = robust_z_score(relative_residual, festive)
        else:
            residual = observed - expected
            history = residual.mask(festive) if exclude_festive_history else residual
            previous = history.shift().rolling(56, min_periods=14)
            spread = previous.std()
            score = (residual - previous.mean()) / spread.where(spread.gt(0))
        rows = pd.DataFrame({"observed": observed, "expected": expected, "z_score": score})
        scores.append(rows.rename_axis("date").reset_index().assign(channel=channel, metric=metric))
    if not scores:
        return pd.DataFrame(columns=ALERT_COLUMNS)
    return pd.concat(scores)[ALERT_COLUMNS].sort_values(["date", "channel", "metric"])


def detect_alerts(
    metrics: pd.DataFrame, threshold: float = ALERT_THRESHOLD, *,
    calendar: PromoCalendar | None = None, version: str = "v2",
) -> pd.DataFrame:
    """Flag unusually large residuals, including during planned promotions."""
    scores = score_alert_metrics(metrics, calendar=calendar, version=version)
    return scores.loc[scores.z_score.abs().ge(threshold)].reset_index(drop=True)


def alert_comparison(detected: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    """Match alerts and labels on exact date, channel and metric."""
    return truth.merge(
        detected, on=["date", "channel", "metric"], how="outer",
        suffixes=("_label", "_detected"), indicator="match",
    ).sort_values(["date", "channel", "metric"])
