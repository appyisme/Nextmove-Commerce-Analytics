"""Evaluate the last eight weekly origins and write CSV and Markdown reports."""

import argparse
import sqlite3
from contextlib import closing
from functools import partial
from pathlib import Path

import pandas as pd

from nextmove.commerce_calendar import load_promo_calendar
from nextmove.forecast.models import (
    prophet_forecast,
    same_weekday_four_week_average,
    same_weekday_last_week,
    xgboost_forecast,
)
from nextmove.kpis import daily_net_revenue

ROOT = Path(__file__).resolve().parents[2]
CHANNELS = ("website", "amazon", "flipkart")
HORIZON = 14
FOLDS = 8
MODELS = {
    "last_week": same_weekday_last_week,
    "four_week_average": same_weekday_four_week_average,
    "prophet": prophet_forecast,
    "xgboost": xgboost_forecast,
}


def rolling_origins(last_date: pd.Timestamp) -> pd.DatetimeIndex:
    """Return eight ascending origins whose forecast windows fit in the data."""
    return pd.date_range(end=last_date - pd.Timedelta(days=HORIZON - 1), periods=FOLDS, freq="7D")


def revenue_history(db: sqlite3.Connection) -> pd.DataFrame:
    """Return a continuous date index of daily revenue by channel."""
    daily = daily_net_revenue(db).loc[lambda rows: rows["channel"].isin(CHANNELS)]
    wide = daily.pivot(index="date", columns="channel", values="net_revenue")
    missing = set(CHANNELS) - set(wide.columns)
    if missing:
        raise ValueError(f"Missing revenue data for channels: {', '.join(sorted(missing))}")

    # Dates without orders are treated as zero within the dataset's observed bounds.
    return wide.asfreq("D").fillna(0.0)


def run_backtest(db: sqlite3.Connection, models=None) -> pd.DataFrame:
    """Return one row per channel, model, origin and forecast target date."""
    models = MODELS if models is None else models
    wide = revenue_history(db)
    origins = rolling_origins(wide.index[-1])
    if (origins[0] - wide.index[0]).days < 28 + HORIZON:
        raise ValueError("Insufficient history for eight complete backtest folds.")

    predictions = []
    for origin in origins:
        dates = pd.date_range(origin, periods=HORIZON)
        for channel in CHANNELS:
            series = wide[channel]
            history = series.loc[series.index < origin]
            actual = series.reindex(dates).to_numpy()
            for model, forecast in models.items():
                predicted = forecast(history, origin, HORIZON).reindex(dates)
                predictions.append(pd.DataFrame({
                    "origin": origin,
                    "date": dates,
                    "channel": channel,
                    "model": model,
                    "actual": actual,
                    "prediction": predicted.to_numpy(),
                }))
    return pd.concat(predictions, ignore_index=True)


def write_dashboard_forecasts(
    history: pd.DataFrame, backtest: pd.DataFrame, output: Path, models=None,
) -> None:
    """Publish a forward forecast and the latest historical comparison."""
    models = MODELS if models is None else models
    origin = history.index[-1] + pd.Timedelta(days=1)
    future = []
    for channel in CHANNELS:
        for name, model in models.items():
            prediction = model(history[channel], origin, HORIZON)
            future.append(pd.DataFrame({
                "origin": origin,
                "date": prediction.index,
                "channel": channel,
                "model": name,
                "actual": float("nan"),
                "prediction": prediction.to_numpy(),
                "window": "forward",
            }))
    latest = backtest.loc[backtest["origin"] == backtest["origin"].max()]
    pd.concat([*future, latest.assign(window="holdout")], ignore_index=True).to_csv(
        output, index=False, float_format="%.6f", date_format="%Y-%m-%d"
    )


def summarise(predictions: pd.DataFrame) -> pd.DataFrame:
    """Pool errors across forecast rows, per channel and across all channels."""
    abs_actual = predictions["actual"].abs()
    abs_error = (predictions["actual"] - predictions["prediction"]).abs()
    errors = predictions.assign(
        abs_actual=abs_actual,
        abs_error=abs_error,
        percentage_error=100 * abs_error / abs_actual.where(abs_actual.ne(0)),
    )
    rows = []
    for channel in (*CHANNELS, "overall"):
        group = errors if channel == "overall" else errors.loc[errors["channel"] == channel]
        for model, forecasts in group.groupby("model", sort=False):
            weight = forecasts["abs_actual"].sum()
            rows.append({
                "channel": channel,
                "model": model,
                "forecasts": len(forecasts),
                "mape_observations": forecasts["percentage_error"].count(),
                "mape_pct": forecasts["percentage_error"].mean(),
                "wape_pct": 100 * forecasts["abs_error"].sum() / weight if weight else None,
            })
    return pd.DataFrame(rows)


def write_results(predictions: pd.DataFrame, csv_path: Path, report_path: Path | None) -> None:
    """Write the same channel-level and overall metrics to both reports."""
    summary = summarise(predictions)
    summary.to_csv(csv_path, index=False, float_format="%.6f")
    if report_path is None:
        return

    def table(rows):
        lines = [
            "| Channel | Model | Forecasts | MAPE | WAPE |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        for row in rows.itertuples(index=False):
            mape = "—" if pd.isna(row.mape_pct) else f"{row.mape_pct:.2f}%"
            wape = "—" if pd.isna(row.wape_pct) else f"{row.wape_pct:.2f}%"
            lines.append(f"| {row.channel} | {row.model} | {row.forecasts} | {mape} | {wape} |")
        return "\n".join(lines)

    origins = ", ".join(predictions["origin"].drop_duplicates().dt.strftime("%Y-%m-%d"))
    report = f"""# Daily net revenue forecast backtest

The target is delivered-order net revenue in INR by order date and sales channel.
Forecasts use the supplied SQLite dataset. Days without order rows within the
observed date range are treated as zero revenue. The evaluation treats the final
order status as known on the order date, as in the synthetic dataset.

## Evaluation

The eight weekly forecast origins are {origins}. Each
origin is the first of 14 forecast dates. Each fit uses an expanding window of
observations strictly before the origin. The latest forecast ends on the final
observed date. Adjacent windows overlap, so one actual date may be scored at
different leads. The tables pool all forecast rows. The overall row for each
model pools all three channels.

## How the backtest keeps future revenue out

- **Cut off observations at each origin.** For a 30 October forecast, each
  channel's training data ends on 29 October. The 14 daily forecasts cover
  30 October to 12 November. Actual revenue for those dates is used only for
  scoring that fold. A later fold can train on dates that have since passed.
- **Freeze what each model can see.** Both weekday baselines reuse pre-origin
  observations throughout the horizon. Prophet fits on the same cut-off
  history. Its future inputs are dates and the predeclared promotion flag.
- **Check the date behind every XGBoost lag.** For the 30 October origin,
  the 7-day lag for 5 November uses 29 October. For 6 November it would
  use 30 October, so the feature is left missing. The 14- and 28-day lags
  use the same strict rule. The 7-day rolling mean uses 23–29 October
  for every forecast date in that fold. XGBoost also trains on simulated
  historical origins with the same feature cut-offs. All their target dates
  precede the current fold's origin.
- **Use calendar information available when issuing the forecast.** Weekday,
  month and day of month are known in advance. The synthetic promotion dates
  are defined in the shared calendar. For live data, save the promotion
  schedule as it was known at each origin and use that version in backtests.

The tests change revenue on and after the origin and verify that the lag
features stay identical. They also check the history and target boundaries of
each fold. Live orders introduce a separate availability issue. Delivery and
return outcomes can arrive after the order date. A live backtest needs
point-in-time records of those updates so it can reconstruct what was known
when each forecast was issued.

## Reading MAPE and WAPE

**Mean absolute percentage error (MAPE)** takes each forecast's absolute error,
divides it by that row's absolute actual revenue, and averages those percentages.
Each non-zero row counts equally. A small actual can produce a large percentage
error, and rows with zero actual revenue are excluded. The CSV's
`mape_observations` shows how many rows were used.

**Weighted absolute percentage error (WAPE)** divides the sum of absolute errors
by the sum of absolute actual revenue. It shows the total forecasting miss per
₹100 of actual revenue. A large rupee miss contributes more to WAPE than a small
one. Errors on zero-revenue days still add to the numerator. WAPE is undefined
when total absolute actual revenue is zero.

| Example day | Actual | Forecast | Absolute error | Percentage error |
| --- | ---: | ---: | ---: | ---: |
| Quiet day | ₹100 | ₹50 | ₹50 | 50% |
| Busy day | ₹1,000 | ₹900 | ₹100 | 10% |

For these two days, **MAPE is 30%** because it averages 50% and 10%.
**WAPE is 13.64%** because the ₹150 total error is divided by ₹1,100 of
actual revenue. Lower is better for both. Both use absolute errors, so
they leave out the direction of any systematic over- or underforecasting.
The overall scores pool the forecast rows across channels. The overall WAPE
therefore reflects the amount of revenue in each channel.

## Overall results

{table(summary.loc[summary["channel"] == "overall"])}

## Results by channel

{table(summary.loc[summary["channel"] != "overall"])}

## What one festive window can teach the models

The synthetic dataset contains one festive window, 10–24 October 2025.
Its 15 days provide observations from one promotion. With no earlier flagged
days, a pre-event forecast has no historical event uplift to estimate.
Once the window enters training, Prophet can estimate one additive festive
adjustment alongside the trend and weekly pattern. Its annual and daily
seasonality are disabled. XGBoost can split on the festive flag and combine
it with calendar or lag features, but its splits may reflect patterns unique
to that October. The weekday baselines have no festive flag. They can carry
unusually high sales forward while those dates are still in their lookbacks.

For the default seed-42 run, every origin is after 24 October. The models can
train on that event, but every score measures post-festive accuracy. A
pre-October origin could test the first-event forecast under a cold start.
To test transfer to a future event, train on multiple past events and score an
entire later event from origins before it begins. Use the dates and promotion
plans known at each origin, compare the same folds against both baselines,
and report festive and ordinary-day errors separately. Until repeated events
are available, any explicit uplift used for planning should be presented as
a scenario assumption. The current calendar flags only the 2025 window.

These results come from a single synthetic year. Adjacent folds share some
actual dates, so the 112 scored rows per channel and model are not 112
independent days. The results measure the fixed model settings on these
folds. Any future tuning should use earlier time-ordered validation and
leave later folds untouched for final scoring.

Regenerate with `python -m nextmove.forecast.backtest` after rebuilding
the database with `python -m data.generate --seed 42`.

"""
    if report_path.exists():
        heading = "## Anomaly detection benchmark"
        _, separator, benchmark = report_path.read_text(encoding="utf-8").partition(heading)
        if separator:
            report += "\n" + separator + benchmark
    report_path.write_text(report, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "nextmove.db")
    parser.add_argument("--promo-calendar", type=Path,
                        help="Known promotion dates, defaulting to promo_calendar.csv beside the DB.")
    parser.add_argument("--csv", type=Path, default=ROOT / "data" / "backtest_results.csv")
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "results.md")
    parser.add_argument("--no-report", action="store_true", help="Publish the CSVs only.")
    parser.add_argument("--predictions", type=Path, default=ROOT / "data" / "forecasts.csv")
    args = parser.parse_args()
    database = args.db.resolve().as_uri() + "?mode=ro"
    calendar = load_promo_calendar(args.promo_calendar or args.db.with_name("promo_calendar.csv"))
    models = MODELS | {
        "prophet": partial(prophet_forecast, calendar=calendar),
        "xgboost": partial(xgboost_forecast, calendar=calendar),
    }
    with closing(sqlite3.connect(database, uri=True)) as db:
        predictions = run_backtest(db, models)
        write_dashboard_forecasts(revenue_history(db), predictions, args.predictions, models)
    write_results(predictions, args.csv, None if args.no_report else args.report)


if __name__ == "__main__":
    main()
