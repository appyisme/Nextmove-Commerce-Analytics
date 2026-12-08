"""Forecast from a daily, date-indexed net revenue series."""

import pandas as pd

from nextmove.commerce_calendar import PromoCalendar, is_festive, load_promo_calendar

LAGS = (7, 14, 28)


def same_weekday_last_week(
    revenue: pd.Series, origin: pd.Timestamp, horizon: int = 14
) -> pd.Series:
    """Repeat the seven observed weekdays immediately before the origin."""
    return _weekday_baseline(revenue, origin, horizon, weeks=1)


def same_weekday_four_week_average(
    revenue: pd.Series, origin: pd.Timestamp, horizon: int = 14
) -> pd.Series:
    """Repeat each weekday's mean over the four weeks before the origin."""
    return _weekday_baseline(revenue, origin, horizon, weeks=4)


def _weekday_baseline(revenue, origin, horizon, weeks):
    dates = pd.date_range(origin, periods=horizon)
    offsets = (dates - origin).days % 7
    previous_week = origin + pd.to_timedelta(offsets - 7, unit="D")
    prior = [
        revenue.reindex(previous_week - pd.Timedelta(weeks=week)).to_numpy()
        for week in range(weeks)
    ]
    values = pd.DataFrame(prior).mean(axis=0, skipna=False)
    if values.isna().any():
        raise ValueError(f"Baseline requires {weeks * 7} consecutive days before the origin.")
    return pd.Series(values.to_numpy(), index=dates)


def _festive(dates, calendar):
    return [int(is_festive(day.date(), calendar)) for day in dates]


def prophet_forecast(
    revenue: pd.Series, origin: pd.Timestamp, horizon: int = 14, *,
    calendar: PromoCalendar | None = None,
) -> pd.Series:
    """Fit Prophet using weekly seasonality and the configured festive calendar."""
    from prophet import Prophet

    calendar = load_promo_calendar() if calendar is None else calendar
    history = revenue.loc[revenue.index < origin]
    training = pd.DataFrame({
        "ds": history.index,
        "y": history.to_numpy(),
        "festive": _festive(history.index, calendar),
    })
    model = Prophet(
        weekly_seasonality=True,
        daily_seasonality=False,
        yearly_seasonality=False,
        uncertainty_samples=0,
    )
    model.add_regressor("festive")
    model.fit(training, seed=42)
    dates = pd.date_range(origin, periods=horizon)
    future = pd.DataFrame({"ds": dates, "festive": _festive(dates, calendar)})
    return pd.Series(model.predict(future)["yhat"].to_numpy(), index=dates).clip(lower=0)


def _features(
    history: pd.Series, origins: pd.DatetimeIndex, targets: pd.DatetimeIndex,
    calendar: PromoCalendar,
) -> pd.DataFrame:
    features = pd.DataFrame({
        "weekday": targets.day_of_week,
        "day_of_month": targets.day,
        "month": targets.month,
        "festive": _festive(targets, calendar),
    }, index=targets)
    for lag in LAGS:
        lag_dates = targets - pd.Timedelta(days=lag)
        # Later leads may point inside their own forecast window.
        available_dates = lag_dates.where(lag_dates < origins)
        features[f"lag_{lag}"] = history.reindex(available_dates).to_numpy()
    end_dates = origins - pd.Timedelta(days=1)
    features["rolling_7_mean"] = history.rolling(7).mean().reindex(end_dates).to_numpy()
    return features


def xgboost_features(
    revenue: pd.Series, origin: pd.Timestamp, horizon: int = 14, *,
    calendar: PromoCalendar | None = None,
) -> pd.DataFrame:
    """Build inference features with revenue observations strictly before the origin."""
    history = revenue.loc[revenue.index < origin]
    targets = pd.date_range(origin, periods=horizon)
    origins = pd.DatetimeIndex([origin]).repeat(horizon)
    calendar = load_promo_calendar() if calendar is None else calendar
    return _features(history, origins, targets, calendar)


def xgboost_forecast(
    revenue: pd.Series, origin: pd.Timestamp, horizon: int = 14, *,
    calendar: PromoCalendar | None = None,
) -> pd.Series:
    """Fit on historical forecast windows and predict all leads without updating actuals."""
    from xgboost import XGBRegressor

    calendar = load_promo_calendar() if calendar is None else calendar
    history = revenue.loc[revenue.index < origin]
    historical_origins = history.index[max(LAGS):len(history) - horizon + 1]
    if historical_origins.empty:
        raise ValueError(f"XGBoost requires at least {max(LAGS) + horizon} days of history.")
    origins = historical_origins.repeat(horizon)
    leads = list(range(horizon)) * len(historical_origins)
    targets = origins + pd.to_timedelta(leads, unit="D")
    training = _features(history, origins, targets, calendar)
    model = XGBRegressor(
        objective="reg:squarederror",
        n_estimators=150,
        max_depth=3,
        learning_rate=0.05,
        random_state=42,
        n_jobs=1,
    )
    model.fit(training, history.reindex(targets).to_numpy())
    features = xgboost_features(history, origin, horizon, calendar=calendar)
    return pd.Series(model.predict(features), index=features.index).clip(lower=0)
