# Synthetic data assumptions

## Scope and reproducibility

NextMove Commerce generates a fully synthetic Indian e-commerce dataset for 1 January through 31 December 2025, inclusive. It covers 365 calendar days across three sales channels, stored as `website`, `amazon` and `flipkart`. All monetary values are numeric amounts in Indian rupees (INR). Dates are stored as `YYYY-MM-DD` with daily granularity and no timestamps or time-zone conversion.

Channel names describe the simulated sales and advertising destinations. The catalogue, customers, transactions and activity are generated locally. Order volumes, fee schedules and behavioural probabilities are modelling inputs and have no empirical calibration against sellers, customers or platform benchmarks.

Run `python -m data.generate --seed 42` from the repository root. The generator uses separate deterministic pseudorandom streams for commerce data and pincodes. Seed 42 is the reference run, and seed 73 is held out for validation. The same seed and implementation reproduce the outputs. The held-out run retains the date range and labelled anomaly definitions, while changing the random draws and planted business scenarios.

The generator creates a fresh SQLite database from [the schema](../sql/schema.sql), enables foreign-key enforcement during loading, and stages all three outputs before replacing the existing files. The outputs are `data/nextmove.db`, `data/anomalies_truth.csv` and `data/scenarios_truth.csv`. The SQLite file is ignored by Git.

## Tables and coverage

| Table | Row grain | Coverage |
| --- | --- | --- |
| `products` | One row per SKU | 40 SKUs in one shared catalogue |
| `orders` | One row per placed order | All three channels every day, with 61,733 orders at seed 42 |
| `order_items` | One row per order and SKU | One to three distinct SKUs per order, including orders with unsuccessful outcomes |
| `fees` | One row per order | Every order has a fee record |
| `sessions` | One row per date and channel | 1,095 rows |
| `ad_spend` | One row per date, ad platform and campaign | Four campaigns per day and 1,460 rows |
| `inventory_snapshots` | One row per snapshot date and SKU | 53 weekly snapshots and 2,120 rows |

Order items reference both orders and products. Fees reference orders, and inventory snapshots reference products. Ad and session data align to orders through dates and sales channel names.

## Catalogue, baskets and pricing

- The catalogue has ten products in each of four categories: Home, Kitchen, Stationery and Accessories. SKUs run from `SKU-001` through `SKU-040`, and names use `Synthetic <category> <number>`.
- Each product's maximum retail price (MRP) is sampled uniformly from ₹399 to ₹2,499 in ₹50 increments. Its unit cost is sampled uniformly between 32% and 53% of its MRP and rounded to two decimals. Both values are fixed across dates and channels.
- Each order contains one, two or three distinct SKUs with probabilities of 78%, 19% and 3%, respectively. SKUs are drawn uniformly without replacement from the full catalogue. All SKUs share the same selection probability, including during the festive period.
- Each line independently contains one, two or three units with probabilities of 91%, 8% and 1%, respectively.
- Each line receives a uniform discount of 2% to 14% outside the festive window and 16% to 29% within it. The per-unit selling price equals MRP times one minus the discount, rounded to two decimals. All units on a line share the same price. Tax, coupon funding and separate promotional rebates have no fields in the generated data.

## Daily orders, payments and outcomes

| Sales channel | Typical orders per day | Assumed conversion rate | Probability of COD | Commission on delivered subtotal |
| --- | ---: | ---: | ---: | ---: |
| `website` | 65 | 3.1% | 48% | 0% |
| `amazon` | 54 | 6.9% | 32% | 14% |
| `flipkart` | 38 | 5.5% | 44% | 12% |

Daily demand starts with a weekday multiplier shared by all channels.

| Day | Monday | Tuesday | Wednesday | Thursday | Friday | Saturday | Sunday |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Multiplier | 0.93 | 0.88 | 0.92 | 0.98 | 1.05 | 1.20 | 1.26 |

- From 10 through 24 October inclusive, demand is multiplied by an additional 1.95. This fixed 15-day festive window also determines discounts and scales ad budgets. Weekly seasonality and the festive window are the only recurring calendar effects. The generator applies no long-term trend or channel-specific holiday calendar.
- The baseline daily order count is typical orders multiplied by the day's demand factor and a uniform random factor from 0.84 to 1.16, then rounded to a whole order. The generator applies any labelled order anomaly after this calculation. Traffic, advertising and stock do not drive the generated order count.
- Order IDs are sequential across the entire dataset, formatted as `ORD-` plus seven digits. Each order independently draws a customer ID from `SYN-00001` through `SYN-24000`, allowing repeat IDs across channels and dates. Repeat IDs arise from random sampling. Every order independently receives a six-digit synthetic pincode from one of eight equally likely prefixes, 910 through 917. They represent simulated clusters with no mapping to customer addresses.
- Cash on delivery (COD) is sampled per order using the channel probabilities above. Remaining orders are prepaid. Each order receives one final status at generation time. The table shows baseline probabilities. In the planted high-RTO clusters, the increase in COD RTO comes entirely from a lower delivery probability.

| Final status | COD | Prepaid |
| --- | ---: | ---: |
| Delivered | 74% | 88.5% |
| Cancelled | 3.5% | 3.5% |
| Return to origin (RTO) | 17% | 2.5% |
| Returned | 5.5% | 5.5% |

The data assigns final outcomes to the order date. There are no separate dispatch, delivery, cancellation or refund timestamps, and status applies to the whole basket.

## Fees

- Commission is calculated on the discounted subtotal of delivered orders at the channel rate above and rounded to two decimals. Cancelled, RTO and returned orders incur zero commission.
- Shipping fees are ₹65 for delivered orders, ₹0 for cancelled orders, ₹110 for RTO orders and ₹125 for returned orders. The tariff applies per order regardless of destination, basket size or channel.
- The `other_fee` column includes ₹12 of handling on every order, including cancellations, plus ₹18 for COD orders that were not cancelled. This gives every status a positive total fee even when commission and shipping are zero.
- The model has no separate storage, payment gateway, tax or overhead charges.

## Sessions and advertising

Each channel's baseline daily sessions equal its baseline order count divided by its assumed conversion rate, multiplied by a uniform factor from 0.90 to 1.10 and rounded to a whole session. Sessions are derived before any order anomaly and can then receive a direct session anomaly. The configured conversion rates are inputs to the traffic and attribution calculations. The realised ratio of orders to sessions varies with random noise, rounding and anomalies.

| Ad platform | Campaign | Destination | Base daily budget |
| --- | --- | --- | ---: |
| `meta` | `website-prospecting` | `website` | ₹3,100 |
| `google` | `website-search` | `website` | ₹2,100 |
| `amazon_ads` | `amazon-sponsored` | `amazon` | ₹2,900 |
| `google` | `flipkart-search` | `flipkart` | ₹1,450 |

All four campaigns run every day. For each campaign, the generator applies the following rules.

1. Multiply the base budget by the weekday and festive demand factors and a uniform factor from 0.86 to 1.14. Round spend to two decimals, then apply any direct spend anomaly.
2. Divide spend by a random cost per click from ₹8 to ₹15 and round to the nearest whole click. Cap clicks at the day's recorded channel sessions minus clicks already allocated to earlier campaigns.
3. Divide clicks by a random click-through rate from 1.2% to 3.5% and round to estimate impressions.
4. Multiply clicks by the channel's assumed conversion rate and round to estimate attributed orders. Cap this estimate at the day's placed orders less orders already attributed to earlier campaigns. The cap includes all statuses.

Meta is processed before Google for the website. Attribution is therefore a same-day aggregate estimate that can depend on campaign order when caps bind. It has no order-level links, conversion lag, attribution window or cross-channel credit. The shared demand factor, the session construction and the caps create dependencies among spend, sessions and orders. They do not establish incremental sales caused by paid advertising.

## Inventory

Inventory is one shared pool per SKU across all three channels. Starting stock is sampled independently in whole units from 130 through 260 per SKU. The generator totals delivered units per SKU at the end of each order date. If available stock is below that total, the generator immediately adds 240 units once, then deducts delivered units. Cancelled, RTO and returned orders have no net inventory effect in this accounting model.

Snapshots record end-of-day stock every seven days, starting Wednesday 1 January and ending Wednesday 31 December. The first snapshot follows the first day's stock movements. The model does not capture warehouse splits, in-transit stock, procurement lead times, replenishment costs or lost sales due to unavailable stock. Snapshot dates follow a seven-day cadence anchored to the start of the dataset. KPI weeks follow the separate SQL calendar convention below.

## Planted business scenarios

The generator intentionally adds one high-ROAS loss scenario and two high-COD-RTO
clusters per benchmark seed. The loss scenario adds a fee to `other_fee` for every
delivered order on the affected channel from the start date through 31 December 2025.
Ad spend and selling prices receive no scenario adjustment. This makes the signal
visible in contribution without directly lowering ROAS.

| Seed | Loss channel | Surcharge start | Extra fee per delivered order | Planted COD RTO probabilities |
| ---: | --- | --- | ---: | --- |
| 42 | Flipkart | 24 November | ₹950 | 911 at 53%, 916 at 60% |
| 73 | Amazon | 1 December | ₹1,050 | 912 at 47%, 917 at 57% |
| 101 | Website | 17 November | ₹1,120 | 910 at 43%, 914 at 49%, 915 at 34% |

The high-risk probabilities apply throughout the year and only to COD orders.
Other clusters use the 17% baseline and prepaid remains 2.5% in every cluster.
`data/scenarios_truth.csv` identifies each intervention, its effective dates,
baseline and planted parameter. Probabilities are inputs and realised rates vary
with the sample. Scenario truth is used for validation.

## Labelled anomalies

The separate seed-101 transfer run uses the promotion dates 16–27 June. Its
five intervention multipliers are 2.45× website sessions on 6 February, 0.58×
Flipkart orders on 12 May, 2.10× Amazon ad spend on 14 July, 1.55× website
orders on 6 October and 0.50× Amazon sessions on 4 December. Generation, the
detector and forecasting use `data/seed101/promo_calendar.csv` for the known
dates. The truth files are used to score the resulting outputs.

To reproduce the seed-101 run without replacing the dashboard's seed-42 artefacts,
run the following commands from the repository root.

```powershell
$dataset = "data/seed101"
$calendar = "$dataset/promo_calendar.csv"
python -m data.generate --seed 101 --output-dir $dataset --promo-calendar $calendar
python -m nextmove.anomalies --db "$dataset/nextmove.db" --promo-calendar $calendar --output "$dataset/detected_anomalies.csv"
python -m nextmove.forecast.backtest --db "$dataset/nextmove.db" --promo-calendar $calendar --csv "$dataset/backtest_results.csv" --predictions "$dataset/forecasts.csv" --no-report
python -m nextmove.recommendations --db "$dataset/nextmove.db" --alerts "$dataset/detected_anomalies.csv" --output "$dataset/recommendations.csv"
```

Each anomaly is a fixed one-day intervention keyed by date, sales channel and metric. The baseline is the rounded value calculated immediately before the intervention for that run. The observed value is the baseline multiplied by the configured factor, rounded to a whole count for orders and sessions or to two decimals for spend.

| Date | Channel | Metric | Label | Multiplier |
| --- | --- | --- | --- | ---: |
| 2025-02-12 | `website` | `sessions` | `traffic_spike` | 3.50 |
| 2025-04-17 | `amazon` | `ad_spend` | `spend_spike` | 4.00 |
| 2025-06-09 | `flipkart` | `orders` | `order_drop` | 0.20 |
| 2025-08-22 | `website` | `orders` | `order_spike` | 3.00 |
| 2025-11-19 | `amazon` | `sessions` | `traffic_drop` | 0.30 |

The truth CSV contains `date`, `channel`, `metric`, `label`, `baseline` and `observed`. The order metric maps to placed-order count, the session metric maps to recorded daily sessions, and the spend metric maps to total campaign spend for the channel and day. Amazon has one campaign, so the direct spend injection equals the entire channel spend for that day.

The five labels identify the directly changed metrics. A traffic intervention can affect clicks, impressions and attribution through the session cap. The spend spike changes the inputs to click and attribution calculations. Order interventions change the number of generated baskets and fees, the attribution cap and potentially delivered stock and revenue. Baseline sessions still use the pre-injection order count. The October uplift and ordinary variation are unlabelled by design.

## Interpretation of the SQL views

- `v_order_revenue` computes gross order value from quantity times discounted selling price and cost of goods sold (COGS) from quantity times unit cost. It exposes those line-based totals for every status.
- `v_weekly_channel_kpis` counts every placed order. Weekly net revenue and COGS use delivered orders only. Fees sum commission, shipping and other fees across all statuses. The return rate combines RTO and returned orders and divides by all placed orders. COD share also uses all placed orders as its denominator. Both rates are rounded to four decimals.
- `v_weekly_roas` divides weekly delivered-order revenue by all campaign spend landing on the same channel and week, rounded to two decimals. The result is blended ROAS and includes delivered revenue from all traffic sources. The view returns SQL `NULL` when spend is absent or non-positive. Contribution margin equals net revenue less COGS, fees and ad spend.
- Both weekly KPI views use SQLite's `strftime('%Y-%W', date)` on the order or spend date. Weeks start on Monday, and the days before the year's first Monday form week 00. The first and last 2025 buckets are partial weeks. The dataset covers 53 week buckets per channel and 159 channel-weeks with positive spend.

The configuration comes from [the generator](../data/generate.py). [The tests](../tests/test_generate.py) verify structural coverage, referential integrity, the presence and calculation of weekly ROAS, agreement between anomaly labels and loaded values, and expected differences in seasonality and RTO rates.
