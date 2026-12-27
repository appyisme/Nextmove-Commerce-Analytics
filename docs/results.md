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

Illustrative development data for the worked example.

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

Held-out forecast dates within each rolling fold of the development dataset.

| Channel | Model | Forecasts | MAPE | WAPE |
| --- | --- | ---: | ---: | ---: |
| overall | last_week | 336 | 19.45% | 18.28% |
| overall | four_week_average | 336 | 20.68% | 19.08% |
| overall | prophet | 336 | 12.31% | 11.83% |
| overall | xgboost | 336 | 13.60% | 13.06% |

## Results by channel

Held-out forecast dates within each rolling fold of the development dataset.

| Channel | Model | Forecasts | MAPE | WAPE |
| --- | --- | ---: | ---: | ---: |
| website | last_week | 112 | 16.21% | 16.18% |
| website | four_week_average | 112 | 18.14% | 17.24% |
| website | prophet | 112 | 11.14% | 11.27% |
| website | xgboost | 112 | 12.80% | 12.80% |
| amazon | last_week | 112 | 18.67% | 18.18% |
| amazon | four_week_average | 112 | 20.90% | 19.94% |
| amazon | prophet | 112 | 11.26% | 11.22% |
| amazon | xgboost | 112 | 12.47% | 12.57% |
| flipkart | last_week | 112 | 23.46% | 22.07% |
| flipkart | four_week_average | 112 | 23.01% | 20.93% |
| flipkart | prophet | 112 | 14.52% | 13.71% |
| flipkart | xgboost | 112 | 15.53% | 14.25% |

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

## Anomaly detection benchmark (v1)

This section describes the legacy detector. See [Promotion-adjusted anomaly detection (v2)](#promotion-adjusted-anomaly-detection-v2) for the current detector.

The legacy detector used the four previous matching weekdays and compared residuals with up to 56 earlier days (minimum 14). The revised detector excludes the known 10–24 October promotion from both historical baselines but still scores promotion days. Both use an absolute z-score threshold of 4. The change was fixed on seed 42 before scoring held-out seed 73. The rules receive no truth labels.

- **Seed 42 detector:** 5/128 exact matches for precision (3.91%) and 5/5 for recall (100.00%).
- **Seed 73 detector:** 5/133 exact matches for precision (3.76%) and 5/5 for recall (100.00%).

Scoring promotion days against an ordinary-day baseline generates a burst of unlabelled detections. The incident merge reduces the follow-up queue even when the underlying alert volume rises.

### Amazon traffic-drop coverage

The detector already covered Amazon's daily `sessions`; the original miss was a threshold miss, rather than an absent input. The promotion made recent residual variation larger.

- **Seed 42.** Observed 215 sessions on 2025-11-19. The legacy expectation was 876.50 (z = -1.54). With festive history excluded, it was 700.50 (z = -5.91). The updated detector flagged it.
- **Seed 73.** Observed 214 sessions on 2025-11-19. The legacy expectation was 862.75 (z = -1.62). With festive history excluded, it was 669.00 (z = -4.42). The updated detector flagged it.

## Recommendation engine benchmark

Alerts on the same channel and in the same direction are merged across metrics when adjacent alert dates are at most three days apart. One recommendation can claim at most one exact date, channel and metric label from its member alerts. Year-end recall uses only labels in the 90-day window. Full-year replay uses all five labels and applies the sample gate using only weeks before each alert.

Raw labelled counts refer to individual exact alert matches. Repeat alerts count extra members beyond one per incident. Unlabelled incidents are merged groups with no matched label. Legacy merged metrics show what the cooldown would have done.

### Seed 42 incident audit

Development data.

| Run | Raw follow-ups | Raw labelled | Raw unlabelled | Repeat alerts | Unlabelled incidents | Merged follow-ups | Raw precision | Incident precision | Incident recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Legacy year-end follow-ups | 23 | 0 | 23 | 20 | 3 | 3 | 0.00% | 0.00% | 0.00% (1 eligible) |
| Updated year-end follow-ups | 124 | 1 | 123 | 120 | 3 | 4 | 0.81% | 25.00% | 100.00% (1 eligible) |
| Updated full-year replay | 128 | 5 | 123 | 120 | 3 | 8 | 3.91% | 62.50% | 100.00% (5 eligible) |

### Seed 73 incident audit

Development data. This seed was originally held out for the legacy audit.

| Run | Raw follow-ups | Raw labelled | Raw unlabelled | Repeat alerts | Unlabelled incidents | Merged follow-ups | Raw precision | Incident precision | Incident recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Legacy year-end follow-ups | 21 | 0 | 21 | 18 | 3 | 3 | 0.00% | 0.00% | 0.00% (1 eligible) |
| Updated year-end follow-ups | 128 | 1 | 127 | 123 | 4 | 5 | 0.78% | 20.00% | 100.00% (1 eligible) |
| Updated full-year replay | 133 | 5 | 128 | 123 | 5 | 10 | 3.76% | 50.00% | 100.00% (5 eligible) |

Example of a repeat: Amazon ad-spend, order and session increases on 10 October belong to one Amazon incident, and same-direction alerts on following days extend it. Flipkart's festival increase is a separate incident and is unlabelled. In the legacy seed-42 year-end set all 23 follow-ups were unlabelled alert rows. The cooldown would have removed 20 repeats and left three unlabelled incidents.

### Seed 42 label recovery

Development data.

| Date | Channel | Label | Full-year replay | Year-end list |
| --- | --- | --- | --- | --- |
| 2025-02-12 | website | traffic_spike | Yes | No |
| 2025-04-17 | amazon | spend_spike | Yes | No |
| 2025-06-09 | flipkart | order_drop | Yes | No |
| 2025-08-22 | website | order_spike | Yes | No |
| 2025-11-19 | amazon | traffic_drop | Yes | Yes |

### Planted scenario recovery

Development data. The second seed was originally held out for this legacy comparison.

| Seed | Recovered | Missed | Unexpected spend/COD recommendations |
| --- | --- | --- | --- |
| 42 | cod_tightening / 911, cod_tightening / 916, loss_making_spend / flipkart | None | None |
| 73 | cod_tightening / 912, cod_tightening / 917, loss_making_spend / amazon | None | None |

### Published seed-42 recommendations

Development data.

| Rule | Count |
| --- | ---: |
| loss_making_spend | 1 |
| restock_risk | 11 |
| cod_tightening | 2 |
| budget_shift | 1 |
| anomaly_follow_up | 4 |

### Worked examples

- **loss_making_spend** — Reduce ad spend on flipkart and review its order costs.
  Evidence includes Blended ROAS 36.75, Contribution margin -261,233.44, Placed orders 1,115.00.
  Four-week low/base/high is ₹239,399.40 / ₹258,743.44 / ₹288,047.48. 4 × min/median/max of weekly max(0, −contribution margin).
- **restock_risk** — Restock SKU-020 before its estimated inventory cover runs out.
  Evidence includes Inventory days of cover at snapshot 3.45, Delivered orders 121.00, Median weekly contribution 23,351.62.
  Four-week low/base/high is ₹74,068.19 / ₹81,910.30 / ₹120,002.19. Min/median/max of weekly max(0, contribution) ÷ 7, multiplied by max(0, 28 − age-adjusted cover).
- **cod_tightening** — Add a COD confirmation step for pincode cluster 916.
  Evidence includes Median weekly cluster COD RTO rate 0.57, Median weekly overall COD RTO rate 0.27, Median weekly excess RTO rate 0.31, Cluster COD orders 220.00.
  Four-week low/base/high is ₹9,679.60 / ₹11,735.52 / ₹16,942.58. 4 × min/median/max of weekly COD orders × positive excess RTO rate × average RTO shipping and allocated ad cost.
- **budget_shift** — Trial a weekly transfer of ₹1,536.80 from website to amazon.
  Evidence includes Candidate weekly transfer 1,536.80, Median weekly contribution change 1,357.28, Shared historical weeks 4.00.
  Four-week low/base/high is ₹5,104.69 / ₹5,429.12 / ₹6,378.18. 4 × min/median/max of the planner's weekly total contribution changes at each recent week's starting budgets.
- **anomaly_follow_up** — Investigate the ad spend, orders, sessions incident for amazon from 2025-10-10.
  Evidence includes Observed ad_spend 7,348.42, Expected ad_spend 3,452.02, Residual z-score 15.40, Alerts in incident 45.00.
  The follow-up carries no monetary estimate.

The held-out seed changes the planted loss channel, fee, start date and high-RTO prefix probabilities while retaining the five anomaly dates and multipliers. It tests different simulated noise and business scenarios, with limited evidence about unseen anomaly types. An unlabelled incident can still be operationally useful.

## Seed 101 transfer check (v1)

The full pipeline ran once with the same detector, absolute z-score threshold of 4, 90-day recommendation window, three-day incident merge, financial thresholds and forecast settings. Seed 101 changes the dates and sizes of all five labelled anomalies. The planned promotion moved to 16–27 June 2025.

Generation, detection and forecasting were given [promo_calendar.csv](../data/seed101/promo_calendar.csv) explicitly. The detector read observations from SQLite and known promotion dates from that calendar. The two truth CSVs were opened only after the pipeline to grade its outputs. A CLI test runs with no truth files and checks that the supplied calendar controls the baseline.

### Detection and anomaly follow-ups (v1)

Development data from the original held-out transfer check. Both tables use the same dataset.

| Evaluation | True positives | False positives | False negatives |
| --- | ---: | ---: | ---: |
| Daily detection, all five labels | 2 | 109 | 3 |
| Published year-end recommendations, labels since 2025-10-03 | 1 | 0 | 1 |
| Same published recommendations, all five labels for coverage | 1 | 0 | 4 |

A detection matches by exact date, channel and metric. For recommendations, one incident can claim at most one exact member-alert match. The year-end row is the operational score. The full-year coverage row scores the same output and includes older labels that the 90-day rule deliberately excludes.

Of the 109 false positives against the labels, 108 fell within the known promotion.

| Date | Channel | Label | Detected | Year-end follow-up |
| --- | --- | --- | --- | --- |
| 2025-02-06 | website | traffic_spike | No | Outside window |
| 2025-05-12 | flipkart | order_drop | No | Outside window |
| 2025-07-14 | amazon | spend_spike | Yes | Outside window |
| 2025-10-06 | website | order_spike | Yes | Yes |
| 2025-12-04 | amazon | traffic_drop | No | No |

### Planted scenarios and other recommendations

- Recovered (4/4). cod_tightening / 910, cod_tightening / 914, cod_tightening / 915, loss_making_spend / website.
- Missed. None.
- Unexpected loss-making-spend or COD recommendations. None.
- restock_risk (5). SKU-031, SKU-004, SKU-040, SKU-016, SKU-028.
- budget_shift (1). Trial a weekly transfer of ₹1,004.09 from amazon to flipkart.

Restocks and budget shifts are outside the planted truth and were not graded as scenario errors.

### Forecast verification

Held-out forecast dates within rolling folds of the transfer dataset, which is now development data.

| Model | Overall MAPE | Overall WAPE |
| --- | ---: | ---: |
| last_week | 15.85% | 15.52% |
| four_week_average | 12.80% | 12.47% |
| prophet | 12.14% | 11.67% |
| xgboost | 12.67% | 12.32% |

### Limitations

- Detector misses. traffic_spike (website, 2025-02-06), order_drop (flipkart, 2025-05-12), traffic_drop (amazon, 2025-12-04).
- In-window recommendation misses. traffic_drop (amazon, 2025-12-04).
- Scenario misses. None. Extra spend or COD actions. None.
- A cold start can suppress early alerts because the detector needs four matching prior weekdays and 14 prior residuals. The year-end queue intentionally omits older incidents.
- Planned promotion dates stay eligible for scoring. Alerts from those dates can be real changes in the simulated series while counting as false positives against the injected labels. The June promotion is outside the forecast holdout, so the forecast scores do not test performance during the promotion.
- The transfer check uses one synthetic year and the same metrics and anomaly types as the earlier datasets. Generalisation to other incident types or real sellers remains untested.

The database and generated CSVs are in [data/seed101](../data/seed101/).

## Promotion-adjusted anomaly detection (v2)

Seeds 42, 73 and 101 are development datasets. Seed 202 is the final held-out
dataset. The detector configuration and the absolute z-score threshold of 4
were fixed before its sole v2 run.

### Diagnosing v1 on seed 101

Development data.

These are Amazon session observations. Residual means observed sessions minus
the v1 same-weekday expectation. For the diagnostic robust score, divide the
residual by the expectation, then subtract the median of the preceding relative
residuals and divide by 1.4826 times their median absolute deviation (MAD).
The diagnostic uses the same trailing 56 calendar days, minimum 14 prior residuals
and exclusion of promotion history as v1. The v1 alert decision used its original
mean and standard-deviation z-score throughout.

| Date | Observed | v1 expected | Residual | Relative residual | v1 z-score | Diagnostic robust z-score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 13 Jun | 720 | 880.00 | −160.00 | −18.2% | −1.84 | −1.79 |
| 16 Jun | 1,377 | 728.75 | +648.25 | +89.0% | +6.71 | +5.87 |
| 20 Jun | 1,851 | 858.00 | +993.00 | +115.7% | +10.47 | +9.17 |
| 27 Jun | 1,692 | 858.00 | +834.00 | +97.2% | +9.26 | +7.58 |
| 28 Jun | 934 | 989.75 | −55.75 | −5.6% | −0.79 | −0.65 |
| 3 Dec | 619 | 694.50 | −75.50 | −10.9% | −0.56 | −0.39 |
| 4 Dec | 334 | 678.75 | −344.75 | −50.8% | −2.98 | −3.12 |
| 5 Dec | 835 | 808.75 | +26.25 | +3.2% | +0.41 | +0.58 |

In June, v1 compared a planned volume increase with an ordinary-day baseline.
The large positive residuals cleared the cutoff even with robust scaling. The
December drop had a −50.8% relative residual. Its prior median was −5.2% and its
scaled MAD was 14.6 percentage points, putting it 3.12 robust standard units
below the centre. The traffic drop remains below the threshold of 4 under either
score. The promotion error and the December miss have different causes.

### What changed

V2 retains the four-prior-weekday ordinary baseline and its exclusion of
past promotion days. On a scheduled day it multiplies that baseline by the
explicit `expected_multiplier` in `promo_calendar.csv`. It scores the relative residual
with the trailing ordinary-day median and scaled MAD described above. The same
threshold applies during and outside promotions. A departure from the scheduled
uplift can still trigger an alert. The detector reads KPI observations and the
calendar. The evaluator opens anomaly labels only after scores are fixed.

The development calendars specify a 1.90× planned uplift versus the generator's
1.95× realised demand multiplier. The September 9–21 holdout calendar specifies
1.75×, and the generator uses 1.82×. The calendar values are predeclared planning
inputs, common across channels and observed metrics. Each score uses historical
observations strictly before the scored day.

### Development comparison

Development data.

TP, FP and FN are shown in that order. A daily prediction matches an exact
date, channel and metric. Incident evaluation replays the full year, retains
the pre-alert sample gate and three-day merge, and allows each incident and
label at most one exact member-alert match. The operational year-end window
does not limit this historical evaluation.

| Seed | Daily v1 TP / FP / FN | Daily v2 TP / FP / FN | Incident v1 TP / FP / FN | Incident v2 TP / FP / FN | Daily promotion FP v1 → v2 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 42 | 5 / 123 / 0 | 5 / 2 / 0 | 5 / 3 / 0 | 5 / 1 / 0 | 123 → 0 |
| 73 | 5 / 128 / 0 | 5 / 9 / 0 | 5 / 5 / 0 | 5 / 9 / 0 | 126 → 0 |
| 101 | 2 / 109 / 3 | 2 / 2 / 3 | 2 / 4 / 3 | 2 / 2 / 3 | 108 → 0 |

V2 removed every promotion false positive on the development seeds. Seed 73
rose from five to nine incident-level false positives because its additional non-promotion alerts were
more isolated. On seed 101, both versions missed the 6 February Website
traffic spike, the 12 May Flipkart order drop and the 4 December Amazon
traffic drop.

### Seed 202 final holdout

Held-out data for the original fixed v2 evaluation.

The [September calendar](../data/seed202/promo_calendar.csv) and the five new
anomaly dates and magnitudes were set before scoring. The v2 detector ran
exactly once on this seed. No detector settings, thresholds or rules were
changed afterwards.

| Level | True positives | False positives | False negatives |
| --- | ---: | ---: | ---: |
| Daily v2 | 3 | 0 | 2 |
| Incident v2 | 3 | 0 | 2 |

Precision was 100% and recall was 60% at both levels, based on five labels.
V2 caught the 3 March Amazon traffic spike, the 30 June Flipkart order spike
and the 16 September Amazon ad-spend spike. The latter fell inside the planned
promotion. Its ₹6,948.27 observed spend exceeded the promotion-adjusted
expectation of ₹4,525.13 and scored +6.12. There were zero promotion false positives.
The [published alerts](../data/seed202/detected_anomalies.csv) preserve the single
held-out run.

### Limitations

- The promotion adjustment addresses scheduled increases. The 4 December
  Amazon traffic drop on seed 101 still falls below the alert threshold. On
  seed 202 the detector also missed both planted declines, the 24 April
  Website order drop and the 27 November Amazon traffic drop.
- Calendar uplift is a single declared multiplier for each promotion. If the
  plan is missing, inaccurate or different by channel or metric, the detector
  can mistake normal promotion behaviour for a deviation or miss a real one.
- Robust scaling limits the effect of outliers on the score distribution.
  The weekday expectation still averages four historical observations, so an
  extreme event can affect later baselines. Small positive MADs can amplify
  ordinary noise, and a zero MAD or insufficient history leaves a day unscored.
  Seed 73 shows that fewer daily false alerts can still yield more false incidents.
- Exact label matching treats unlabelled changes as false positives. The
  same-channel, same-direction three-day merge can group unrelated alerts or
  split a longer incident. Five held-out labels from one synthetic year provide
  limited evidence about performance on real sellers.

### V2 threshold sensitivity on development data

This retrospective sweep treats seeds 42, 73, 101 and 202 as **development
data**. The original frozen seed-202 result remains above. For each seed, the
same v2 scores were filtered at five cutoffs. Daily counts use exact date,
channel and metric matches. Incident counts use the full-year replay with the
same sample gate, three-day merge and one-to-one label matching. The dashboard
still uses an absolute z-score cutoff of **4**.

| Seed | Absolute z cutoff | Daily TP | Daily FP | Daily FN | Incident TP | Incident FP | Incident FN |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 42 | 2.5 | 5 | 33 | 0 | 5 | 28 | 0 |
| 42 | 3.0 | 5 | 13 | 0 | 5 | 12 | 0 |
| 42 | 3.5 | 5 | 5 | 0 | 5 | 4 | 0 |
| 42 | 4.0 | 5 | 2 | 0 | 5 | 1 | 0 |
| 42 | 5.0 | 5 | 0 | 0 | 5 | 0 | 0 |
| 73 | 2.5 | 5 | 41 | 0 | 5 | 35 | 0 |
| 73 | 3.0 | 5 | 20 | 0 | 5 | 20 | 0 |
| 73 | 3.5 | 5 | 9 | 0 | 5 | 9 | 0 |
| 73 | 4.0 | 5 | 9 | 0 | 5 | 9 | 0 |
| 73 | 5.0 | 5 | 3 | 0 | 5 | 3 | 0 |
| 101 | 2.5 | 4 | 27 | 1 | 4 | 23 | 1 |
| 101 | 3.0 | 4 | 10 | 1 | 4 | 8 | 1 |
| 101 | 3.5 | 2 | 4 | 3 | 2 | 4 | 3 |
| 101 | 4.0 | 2 | 2 | 3 | 2 | 2 | 3 |
| 101 | 5.0 | 1 | 0 | 4 | 1 | 0 | 4 |
| 202 | 2.5 | 5 | 35 | 0 | 5 | 30 | 0 |
| 202 | 3.0 | 5 | 6 | 0 | 5 | 6 | 0 |
| 202 | 3.5 | 5 | 0 | 0 | 5 | 0 | 0 |
| 202 | 4.0 | 3 | 0 | 2 | 3 | 0 | 2 |
| 202 | 5.0 | 3 | 0 | 2 | 3 | 0 | 2 |

On seed 202, reducing the cutoff from 4 to 3.5 recovers two labels in this
development sweep. On seed 101, recovering two extra labels at 3.0 raises
daily false positives from 2 to 10 and incident false positives from 2 to 8.
The four-seed sweep cannot establish a cutoff for future unseen data.

### Limitations of single-day decline detection

The three declines highlighted in the prior summary were shallow **relative
to historical variation**, despite substantial percentage drops. The Amazon
traffic drop on seed 101 scored −3.12, and the Website order drop and Amazon
traffic drop on seed 202 scored −3.82 and −3.69. The sweep also confirms a
fourth below-cutoff decline, the Flipkart order drop on seed 101, at −3.05.
These four labels are single-day injections. The experiment provides no
evidence that any were sustained over multiple days.

Single-day robust z-scores are weak for shallow declines and for sustained
changes whose individual days each fall below the cutoff. Future work is to
pair v2 with a directional sustained-shift detector, such as a one-sided CUSUM
on promotion-adjusted residuals. Evaluate it on independently generated
multi-day declines and report incident precision, recall and detection delay.
