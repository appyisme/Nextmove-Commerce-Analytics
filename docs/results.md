# Daily net revenue forecast backtest

The target is delivered-order net revenue in INR by order date and sales channel.
Forecasts use the supplied SQLite dataset. Days without order rows within the
observed date range are treated as zero revenue. The evaluation treats the final
order status as known on the order date, as in the synthetic dataset.

## Evaluation

The eight weekly forecast origins are 2025-10-30, 2025-11-06, 2025-11-13, 2025-11-20, 2025-11-27, 2025-12-04, 2025-12-11, 2025-12-18. Each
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

| Channel | Model | Forecasts | MAPE | WAPE |
| --- | --- | ---: | ---: | ---: |
| overall | last_week | 336 | 18.75% | 17.74% |
| overall | four_week_average | 336 | 20.50% | 18.80% |
| overall | prophet | 336 | 11.90% | 11.34% |
| overall | xgboost | 336 | 12.74% | 12.04% |

## Results by channel

| Channel | Model | Forecasts | MAPE | WAPE |
| --- | --- | ---: | ---: | ---: |
| website | last_week | 112 | 15.86% | 15.81% |
| website | four_week_average | 112 | 17.14% | 16.33% |
| website | prophet | 112 | 10.38% | 10.40% |
| website | xgboost | 112 | 11.33% | 11.12% |
| amazon | last_week | 112 | 18.53% | 18.12% |
| amazon | four_week_average | 112 | 20.92% | 20.00% |
| amazon | prophet | 112 | 10.91% | 10.84% |
| amazon | xgboost | 112 | 12.02% | 11.93% |
| flipkart | last_week | 112 | 21.85% | 20.52% |
| flipkart | four_week_average | 112 | 23.44% | 21.31% |
| flipkart | prophet | 112 | 14.41% | 13.73% |
| flipkart | xgboost | 112 | 14.87% | 13.78% |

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

## Anomaly detection benchmark

On the seed-42 dataset, the offline detector raised 27 alerts and matched four
of the five injected labels exactly by date, channel and metric. Precision
against those labels was 14.81%, and recall was 80%. The Amazon session drop
on 19 November was missed. The 23 unmatched alerts fall around the start of
the festive promotion, which the synthetic truth labels do not annotate.

The detector estimates weekday seasonality from the previous four matching
weekdays and flags absolute residual z-scores of at least four. It uses up to
56 earlier residuals and needs at least 14 with non-zero spread. The festive
promotion is absent from the detector's inputs. These scores measure agreement
with the injected labels and can understate the value of alerts about genuine
shifts in the simulated series. Regenerate with `python -m nextmove.anomalies`.
