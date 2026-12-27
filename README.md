# Nextmove-Commerce-Analytics
E-commerce growth analytics: KPIs, forecasts, anomaly alerts and budget recommendations." Add topics like analytics, ecommerce, forecasting, fastapi, streamlit, sql and python.

## Generate the synthetic dataset

Run `python -m data.generate --seed 42` from the repository root. The generator replaces
`data/nextmove.db` and `data/anomalies_truth.csv` with a reproducible January to December
2025 dataset for the website, Amazon and Flipkart. The CSV records each injected
anomaly's date, channel, metric, label, baseline and observed value.

## Data
All non-Olist data is synthetic. Regenerate the database with:
python -m data.generate --seed 42
See docs/data-notes.md for the assumptions behind it.

## Query KPIs in Python

Install the dependencies with `python -m pip install -r requirements.txt`. KPI functions
take an open SQLite connection and return pandas DataFrames. The caller manages the
connection. Generate the database again if it was created before the KPI views were added.

```python
from contextlib import closing
from sqlite3 import connect

from nextmove.kpis import weekly_roas

with closing(connect("data/nextmove.db")) as db:
    metrics = weekly_roas(db)
```

| Function | Output and calculation |
| --- | --- |
| `weekly_channel_kpis` | One row per sales channel and SQLite Monday-based week with order items. Net revenue and COGS count delivered orders. Fees cover every order status. The existing weekly return rate combines returned and RTO orders. |
| `weekly_roas` | One row per channel-week with orders or ad records. Blended ROAS is delivered revenue divided by positive ad spend. It is missing for zero, negative or absent spend and is zero when spend is positive and revenue is zero. Contribution margin subtracts delivered COGS, all order fees and ad spend from net revenue. |
| `return_and_rto_rates` | One row per observed channel and payment mode across the database. Returned and RTO orders are counted separately, each divided by all placed orders in the group, including cancellations. |
| `sku_contribution_margin` | One row per SKU appearing in an order, across dates and channels. Delivered revenue less delivered COGS and allocated fees from all order statuses. Fees are allocated by each line's share of the discounted basket value, or by its share of units when the basket value is zero. Fees are allocated at full precision. Ad spend is tracked at channel level and is excluded from the SKU metric. |
| `inventory_days_of_cover` | One row per SKU snapshot. On-hand units are divided by the average daily delivered units across all channels over 28 calendar days ending on the snapshot date. The denominator uses all 28 days, so days with no recorded deliveries, including days before the first observed order, contribute zero. Days of cover is missing when no units were delivered in the window. |

## Backtest daily net revenue forecasts

Install the development dependencies, rebuild the synthetic database for the daily revenue view, and
run the rolling backtest from the repository root.

```powershell
python -m pip install -r requirements-dev.txt
python -m data.generate --seed 42
python -m nextmove.forecast.backtest
```

The backtest evaluates both weekday baselines, Prophet and XGBoost across the last eight
weekly origins. See [the backtest report](docs/results.md) for the methodology and error
tables. The same metrics are available in [CSV format](data/backtest_results.csv).

## Run the dashboard

From the repository root, install the runtime dependencies and start Streamlit.

```powershell
python -m pip install -r requirements.txt
streamlit run app/main.py
```

From a different working directory, pass the absolute path to `app/main.py`.
Open the local URL printed by Streamlit. The first page explains the data, navigation
and known limitations. It reads the app version from the root `VERSION` file.
If the SQLite database is missing, the app shows progress while it builds the
default seed-42 database. Overview and Channel profit
use the selected inclusive date range and channels. The Forecast and Alerts pages
load precomputed CSVs shipped in `data/`. If you change the synthetic data, install
`requirements-dev.txt` before refreshing those files offline.

Channel profit and Next moves offer dated CSV downloads of the displayed rows after
filters and formatting. Expand Methodology beneath a chart or KPI group for its
definitions and sources.

```powershell
python -m nextmove.forecast.backtest
python -m nextmove.anomalies
```

The Budget planner starts from median historical weekly spend per channel. It fits
weekly net revenue against `log(1 + spend / scale)`, where scale is the median
positive weekly spend and the fitted slope is constrained to be non-negative.
A transfer keeps total ad spend constant. Projected contribution changes apply
each channel's historical combined COGS and order-fee share to the revenue change,
then subtract the change in ad spend. The curve describes association in the
synthetic data. The planner flags projected budgets outside the fitted spend range.

## Run tests and lint

The runtime requirements cover the Streamlit app. The development requirements
also install the modelling libraries, pytest, pytest-cov and Ruff. CI runs the
full suite on Python 3.11 with synthetic and invented fixture data.

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
```

## Generate recommendations

Rebuild the synthetic database if it predates the recommendation views. Then generate
the CSV that powers the Next moves page.

```powershell
python -m data.generate --seed 42
python -m nextmove.anomalies --version v2
python -m nextmove.recommendations
```

See [Recommendation rules](docs/recommendations.md) for evidence, thresholds and limitations.

## Anomaly detector versions

`python -m nextmove.anomalies` runs v2. Use `--version v1` to reproduce the
archived baseline. V2 reads the dataset's `promo_calendar.csv` with inclusive
`start_date`, `end_date` and `expected_multiplier` columns. To reproduce the
side-by-side development evaluation, run
`python -m nextmove.anomalies.evaluate development`. The dashboard CSVs use v2 at
the unchanged cutoff of 4. The historical v1 tables and the original seed-202
holdout remain in [the results report](docs/results.md). Run
`python -m nextmove.anomalies.evaluate sensitivity` for the separate four-seed
development sweep.

## Olist real data

Open **Real data** in the dashboard and upload the six Olist CSVs. For the
local import command, mappings, currency and KPI definitions, see
[docs/connectors.md](docs/connectors.md).

The **Delivery risk** page reads the frozen local experiment results. See
[docs/late-delivery.md](docs/late-delivery.md) for the run command, leakage
controls, model card and holdout metrics.
