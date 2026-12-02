# Nextmove-Commerce-Analytics
E-commerce growth analytics: KPIs, forecasts, anomaly alerts and budget recommendations." Add topics like analytics, ecommerce, forecasting, fastapi, streamlit, sql and python.

## Generate the synthetic dataset

Run `python -m data.generate --seed 42` from the repository root. The generator replaces
`data/nextmove.db` and `data/anomalies_truth.csv` with a reproducible January to December
2025 dataset for the website, Amazon and Flipkart. The CSV records each injected
anomaly's date, channel, metric, label, baseline and observed value.

## Data
All data is synthetic. Regenerate the database with:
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

Install the dependencies, rebuild the synthetic database for the daily revenue view, and
run the rolling backtest from the repository root.

```powershell
python -m data.generate --seed 42
python -m nextmove.forecast.backtest
```

The backtest evaluates both weekday baselines, Prophet and XGBoost across the last eight
weekly origins. See [the backtest report](docs/results.md) for the methodology and error
tables. The same metrics are available in [CSV format](data/backtest_results.csv).
