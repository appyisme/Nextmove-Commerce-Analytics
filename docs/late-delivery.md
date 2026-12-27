# Olist late-delivery risk

Of 96,478 delivered orders in the local Olist import, 96,470 had usable dates.
There were **6,534 late (6.77%)** and **89,936 on time (93.23%)**. Eight delivered
orders lacked usable timestamps for scoring. The connector's SQL view compares
the delivered-to-customer calendar date with the estimated delivery calendar
date. Delivery on the promised date counts as on time. Cancelled and other
non-delivered orders are outside the target.

## Run locally

Install the development dependencies, load the public CSVs into the separate
local Olist database as described in [Olist connector](connectors.md), then run:

```powershell
python -m nextmove.delivery_risk
python -m nextmove.delivery_risk.publish
streamlit run app/main.py
```

Keep the public CSVs in the ignored local `data/raw/olist/` directory, including
seller and optional geolocation metadata. The command reads SQLite in read-only
mode. It writes aggregate sections to the ignored
`data/late_delivery_results.csv` and refuses to overwrite an existing result.
To publish an existing run, execute `python -m nextmove.delivery_risk.publish`.
The dashboard reads `data/published/late_delivery_aggregates.csv`. The export
contains only holdout model metrics with bootstrap intervals, calibration bins,
validation cost-curve points and summaries by purchase month and customer
state. It suppresses bins and groups with fewer than 50 orders and copies
the stored values at their original precision. The exporter reads only the
saved aggregate CSV.

## Model card

- **Intended use.** Explore prioritisation of customer follow-up at order approval.
  Use a separate policy for pending, cancelled or undelivered orders. The model
  estimates risk for the historical delivered cohort.
- **Features.** Purchase hour, weekday and month, approval delay, promised
  delivery window in fractional days, item price and freight totals in BRL,
  item count, mean item weight and dimensions, category and seller state of the
  first numbered order item, customer state, and first payment type by sequence.
  Negative or absent approval delays are treated as missing, with purchase
  time used for such orders' decision timestamps. Numeric imputation and
  scaling and categorical encoding are fitted solely on training data.
- **Distance.** Mean available line-level great-circle distance from seller to
  customer ZIP-prefix centroids. Centroids are arithmetic means of deduplicated
  coordinate pairs within a broad Brazil bounding box. Missing distances stay
  missing until train-only imputation. A centroid is approximate and cannot
  represent carrier routes, dispatch locations or travel time.
- **Leakage controls.** Feature reads explicitly allowlist the required fields.
  Delivery and review outcomes live outside the predictor matrix. No seller
  history, carrier hand-off times, review features or shipping deadlines are used.
  Orders already delivered at their recorded decision timestamp are excluded
  as ineligible for an approval-time prediction.
  A whole purchase day stays in one split. For train and validation, orders
  must have been approved or at their purchase-time fallback and actually
  delivered strictly before the next period starts. Imputation, encoding
  and candidate fits use only training orders. Candidate settings, model
  selection and thresholds use validation. Each frozen model scores the same
  final period once, and all test views reuse those predictions.
- **Model selection.** The naive baseline predicts the mature training late
  rate. The promised-window baseline uses smoothed training late rates for
  windows up to 10, 20 and 30 days and above 30 days, using 20 prior observations
  at the training rate per bin. Logistic regression tries C of 0.1 and 1.
  XGBoost tries depth 3 with 140 trees and depth 5 with 200 trees, both at
  learning rate 0.05. Validation average precision selects settings and the
  preferred model. There is no refit on validation.
- **Limits and failure cases.** Olist has one historical observation period
  in Brazil. Checkout attributes are presumed available as exported. The data
  does not version the promised date, payment type, seller location or product
  dimensions, so changes made after checkout cannot be ruled out. Time cutoffs
  remove orders still in transit at development boundaries, which may
  underrepresent long or late deliveries. The delivered-only target excludes
  non-delivery failures. Small states and partial months can produce unstable
  scores. Local service changes and unusually disrupted periods may shift risk.
  Test bootstrap intervals resample orders independently, hold policy fixed
  and do not capture temporal dependence, fitting uncertainty or future drift.

## Alert costs and metric definitions

The default false alarm costs R$5, an assumed incremental outreach cost applied
only to on-time orders. The default missed-late cost uses the mature training
gap between average on-time and late review scores, multiplied by an assumed
R$20 per star. Eligible answers were recorded from delivery through the training
cutoff, excluding answers at or after that cutoff. Multiple reviews are averaged
per order after excluding ambiguous duplicate keys. Review gaps may reflect
product quality, response bias and other confounders. The conversion to BRL is
illustrative. It does not measure money lost, the cost of an actual intervention,
or savings from outreach. True positives and true negatives carry zero cost
under this simplified policy. If outreach costs also apply to true positives,
or outreach cannot prevent the loss, the illustrative policy changes.

The policy minimises false alarms × false-alarm cost plus missed late orders ×
missed-late cost on validation. Alerts include scores equal to the threshold.
Tied costs favour fewer alerts. `--contact-cost`, `--star-value` and
`--miss-cost` configure the assumptions before evaluation. Use a separate
output path for a separately registered run, and a fresh holdout for new
model choices.

PR-AUC is reported as average precision, which weights precision by the gain
in recall as the threshold falls. The naive PR-AUC is the final period's late
rate. ROC-AUC measures how often a late order ranks above an on-time one.
Precision is the share of flagged orders that were late. Recall is the share
of late orders flagged. Precision is shown as zero when there are no alerts.
Brier score is mean squared probability error, where lower is better. Reliability
curves compare average predicted risk with the observed late rate in populated
10-point probability bands. The test table gives 95% percentile intervals.
The selected model's state and purchase-month tables use its single validation
threshold for every group. Ranking scores need both classes and recall needs
at least one late order. A dash indicates an unavailable metric.


## Recorded experiment

After excluding 61 orders delivered at or before the recorded decision, the modelling cohort had 96,409 orders and 6,533 late orders. ZIP-prefix distance was available for 95,932 orders in this cohort.

| Period | First purchase | Last purchase | Assigned | Used | Late among used |
| --- | --- | --- | --- | --- | --- |
| Train | 2016-09-15 | 2018-03-02 | 57,835 | 54,159 | 2,741 |
| Validation | 2018-03-03 | 2018-05-25 | 19,245 | 17,245 | 1,407 |
| Test | 2018-05-26 | 2018-08-29 | 19,329 | 19,329 | 673 |

**Logistic regression** was selected by validation average precision. All four policies were locked before predicting the final period.

| Model | Selected setting | Validation PR-AUC | Alert threshold |
| --- | --- | --- | --- |
| Naive | Training late rate | 0.082 | No alerts |
| Promised window | Smoothed training rates in four fixed bins | 0.090 | No alerts |
| Logistic regression | C=0.1 | 0.155 | 20.62% |
| XGBoost | depth=3, trees=140 | 0.141 | 16.52% |

### Final test performance

Brackets show 95% percentile intervals from 300 paired bootstrap draws.

| Model | Threshold | TP | FP | FN | PR-AUC | ROC-AUC | Precision | Recall | Brier score |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Naive | No alerts | 0 | 0 | 673 | 0.035 [0.032, 0.037] | 0.500 [0.500, 0.500] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.034 [0.031, 0.036] |
| Promised window | No alerts | 0 | 0 | 673 | 0.081 [0.072, 0.089] | 0.705 [0.687, 0.724] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.033 [0.031, 0.035] |
| Logistic regression | 20.62% | 18 | 107 | 655 | 0.073 [0.064, 0.084] | 0.717 [0.702, 0.733] | 0.144 [0.088, 0.202] | 0.027 [0.016, 0.041] | 0.034 [0.031, 0.036] |
| XGBoost | 16.52% | 8 | 36 | 665 | 0.094 [0.086, 0.108] | 0.765 [0.749, 0.782] | 0.182 [0.083, 0.306] | 0.012 [0.005, 0.021] | 0.033 [0.030, 0.035] |

The dashboard plots reliability from the calibration rows of the results CSV. Each point compares the mean risk score and the observed late rate among the orders in that band.

### Validation cost sensitivity

Average training review score was 4.28 for on-time orders (50,126 reviewed) and 3.67 for late orders (801 reviewed). The 0.61-star gap implies an illustrative missed-late penalty of R$ 12.15 versus R$ 5.00 for a false alarm, a 2.43× ratio.

| Miss / false alarm | Threshold | TP | FP | FN | Illustrative penalty (BRL) |
| --- | --- | --- | --- | --- | --- |
| 1.00× | 31.03% | 4 | 1 | 1,403 | 7,020.00 |
| 2.00× | 20.62% | 11 | 12 | 1,396 | 14,020.00 |
| 2.43× (review proxy) | 20.62% | 11 | 12 | 1,396 | 17,017.34 |
| 5.00× | 6.82% | 349 | 1,315 | 1,058 | 33,025.00 |
| 10.00× | 4.24% | 701 | 3,878 | 706 | 54,690.00 |
| 20.00× | 1.55% | 1,343 | 14,237 | 64 | 77,585.00 |

Compare alert volumes across rows. The penalty itself changes with the assumed missed-late cost, so absolute totals across ratios do not measure policy savings.

### Purchase month on the final test period

| Purchase month | Orders | Late | Late rate | PR-AUC | ROC-AUC | Precision | Recall | Brier score |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2018-05 | 760 | 2 | 0.3% | 0.019 | 0.884 | 0.000 | 0.000 | 0.003 |
| 2018-06 | 6,094 | 71 | 1.2% | 0.056 | 0.777 | 0.200 | 0.014 | 0.012 |
| 2018-07 | 6,130 | 208 | 3.4% | 0.066 | 0.645 | 0.176 | 0.043 | 0.033 |
| 2018-08 | 6,345 | 392 | 6.2% | 0.087 | 0.618 | 0.116 | 0.020 | 0.058 |

### Customer state on the final test period

| Customer state | Orders | Late | Late rate | PR-AUC | ROC-AUC | Precision | Recall | Brier score |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AC | 11 | 0 | 0.0% | — | — | 0.000 | — | 0.004 |
| AL | 66 | 4 | 6.1% | 0.096 | 0.560 | 0.133 | 0.500 | 0.069 |
| AM | 30 | 0 | 0.0% | — | — | 0.000 | — | 0.002 |
| AP | 11 | 0 | 0.0% | — | — | 0.000 | — | 0.005 |
| BA | 640 | 28 | 4.4% | 0.048 | 0.534 | 0.000 | 0.000 | 0.046 |
| CE | 216 | 1 | 0.5% | 0.050 | 0.912 | 0.000 | 0.000 | 0.011 |
| DF | 468 | 13 | 2.8% | 0.073 | 0.604 | 0.000 | 0.000 | 0.027 |
| ES | 363 | 14 | 3.9% | 0.131 | 0.609 | 0.333 | 0.071 | 0.038 |
| GO | 347 | 9 | 2.6% | 0.068 | 0.730 | 0.000 | 0.000 | 0.026 |
| MA | 115 | 14 | 12.2% | 0.236 | 0.677 | 0.308 | 0.286 | 0.102 |
| MG | 2,139 | 21 | 1.0% | 0.028 | 0.706 | 0.000 | 0.000 | 0.010 |
| MS | 138 | 13 | 9.4% | 0.458 | 0.849 | 0.000 | 0.000 | 0.082 |
| MT | 152 | 1 | 0.7% | 0.010 | 0.371 | 0.000 | 0.000 | 0.011 |
| PA | 161 | 3 | 1.9% | 0.050 | 0.681 | 0.000 | 0.000 | 0.023 |
| PB | 114 | 5 | 4.4% | 0.420 | 0.745 | 0.250 | 0.400 | 0.040 |
| PE | 324 | 14 | 4.3% | 0.062 | 0.622 | 0.000 | 0.000 | 0.044 |
| PI | 86 | 11 | 12.8% | 0.165 | 0.543 | 0.000 | 0.000 | 0.114 |
| PR | 977 | 16 | 1.6% | 0.031 | 0.681 | 0.000 | 0.000 | 0.016 |
| RJ | 2,216 | 69 | 3.1% | 0.112 | 0.774 | 0.143 | 0.116 | 0.032 |
| RN | 87 | 0 | 0.0% | — | — | 0.000 | — | 0.012 |
| RO | 37 | 0 | 0.0% | — | — | 0.000 | — | 0.004 |
| RR | 10 | 0 | 0.0% | — | — | 0.000 | — | 0.006 |
| RS | 943 | 18 | 1.9% | 0.053 | 0.654 | 0.000 | 0.000 | 0.020 |
| SC | 621 | 10 | 1.6% | 0.054 | 0.669 | 0.000 | 0.000 | 0.020 |
| SE | 76 | 2 | 2.6% | 0.041 | 0.527 | 0.000 | 0.000 | 0.039 |
| SP | 8,926 | 404 | 4.5% | 0.135 | 0.780 | 1.000 | 0.002 | 0.042 |
| TO | 55 | 3 | 5.5% | 0.131 | 0.756 | 0.000 | 0.000 | 0.051 |

### What the holdout shows

XGBoost ranked orders best on the final period (0.094 PR-AUC). The selected
logistic model scored 0.073, above the naive 0.035 and below the promised-window
baseline's 0.081. The validation ranking did not carry over to the holdout.
The logistic policy flagged 125 orders and caught 18 of 673 late deliveries.
This operating point would miss most late orders.

The selected model overpredicted risk in its two most populated bands. Its
mean prediction was 4.3% versus 3.1% observed across 17,366 orders in the
lowest band and 13.2% versus 6.4% observed across 1,824 in the next band.
The highest score band contained a single order. The observed late rate
rose from 1.2% in June to 6.2% in August, while ROC-AUC fell from 0.777 to
0.618. In São Paulo, the policy caught one of 404 late orders despite a
ROC-AUC of 0.780. These results show how low recall at the chosen threshold
can coexist with useful ranking. Separately, the historical export may
underrepresent orders still in transit near the end of collection.

### Post-hoc report on the already-scored holdout

These results use each model's original validation-chosen threshold. Alerts
raised are the sum of the stored true and false positives.

| Model | Validation-chosen threshold | Precision | Recall | Alerts raised |
| --- | ---: | ---: | ---: | ---: |
| XGBoost | 16.52% | 18.18% | 1.19% | 44 |
| Promised-window rule | No alerts | 0.00% | 0.00% | 0 |

Precision is reported as zero by convention for a policy that raised no alerts.
