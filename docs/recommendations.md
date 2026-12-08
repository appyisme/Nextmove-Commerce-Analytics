# Recommendation rules

Run `python -m nextmove.recommendations` after building the current schema and generating
`data/detected_anomalies.csv` with the v2 detector. The historical v1 benchmark in the
results report uses archived v1 detections.
The engine reads SQLite and the precomputed alerts, writes `data/recommendations.csv`, and
returns the same records as a pandas DataFrame through `recommend(db, alerts)`. CSV evidence
cells contain JSON lists. Impact fields are blank when the evidence supports an investigation
only. Every evidence item names the metric, value, time window and its source.

## Defaults and ranking

The cutoff is the latest order date in SQLite, with an optional historical cutoff in Python.
The financial rules use the last four complete Monday-to-Sunday weeks. A candidate needs at
least three usable weeks and 30 orders in total. Restock uses delivered orders, and COD uses
COD orders. Budget transfers also require three aligned weeks. Alerts use the same sample
guard on complete weeks before the alert. See [configuration](../nextmove/recommendations/config.py).
Sample, cost and stock data gaps are logged at INFO.

Impact amounts are in INR over the next four weeks. Low, base and high use the minimum,
median and maximum of weekly scenarios. They describe historical variation and do not give
a probability range. Records sort by base impact descending, then by high, medium or low
confidence and stable ID. Unpriced alerts rank after priced actions. Conflicting spend actions
that affect either channel in a transfer are de-duplicated in rank order. Separate alerts
from the same incident share one recommendation, as described below.

## Loss-making ad spend

A channel qualifies when blended ROAS exceeds 3× and total contribution is negative in the
lookback. `channel_profit` supplies pooled ROAS and contribution after COGS, ad spend and
fees on all order statuses. For each week take the positive part of the negative contribution,
then multiply the minimum, median and maximum weekly loss by four. This gives the amount
exposed if the recent cost and loss pattern persists. A spending cut can also reduce sales
and cannot guarantee recovery of the full loss. The rule evaluates channels because orders
have no campaign attribution key.

## Restock risk

For each selling SKU, take its latest stock snapshot on or before the cutoff. Skip snapshots
older than seven days. Subtract the snapshot age from days of cover, flooring at zero.
Trigger below seven days of adjusted cover if median recent weekly contribution is positive.
Use weekly SKU contribution after order fees and returns, flooring it at zero and dividing
by seven. Multiply the resulting minimum, median and maximum daily amounts by the expected
days without stock, calculated as 28 minus adjusted cover. This assumes demand continues and
stock stays unavailable after depletion. Ad spend, replenishment costs, supplier lead times
and substitution are outside the estimate.

## COD tightening

A cluster is the first three digits of a pincode, preserving leading zeroes. Compare its
weekly COD RTO rate with the overall weekly COD RTO rate, including unlocated COD orders
in the overall comparator. The median weekly gap must reach eight percentage points.
For each week, multiply positive excess rate by cluster COD order count and then by average
shipping and ad cost per RTO order. Multiply the minimum, median and maximum weekly amounts
by four. The stored RTO shipping fee covers both directions in the synthetic fee convention.
Ad cost is a proxy that allocates channel-day spend evenly across all placed orders on that
day. Weeks with no RTO contribute zero. Skip clusters with missing shipping or ad-cost
inputs on RTO orders. Previously spent ad money is sunk. The estimate describes avoidable
exposure under the assumed rate improvement and does not measure cash that can be recovered.
The planted seed-42 and held-out clusters provide separate scenario checks alongside the toy tests.

## Budget shift

Fit existing budget planner curves to complete historical channel-weeks up to the cutoff.
For each ordered pair, propose up to 10% of the source's median spend on the aligned recent
weeks. Cap the amount so both channels remain within their historical spend ranges in every
scenario. Run the planner for that same transfer at each recent week's observed starting
budgets. Keep candidates with positive median contribution change. Multiply the minimum,
median and maximum combined weekly changes by four. Curves show historical association
rather than causation and are sensitive to promotions, cost mix and channel interaction.

## Anomaly follow-up

Eligible alerts use the last 90 calendar days and the order-history gate. Consecutive alerts
on the same channel and with the same z-score direction merge when their dates are no more
than three days apart, including across metrics. The first alert determines the recommendation
ID, and the largest absolute z-score supplies the detailed evidence. The CSV includes every
member's key in `alert_keys`. Nearby unrelated events can merge, and long gaps can split an
incident. Alerts carry no rupee estimate.

The benchmark gives each recommendation credit for at most one injected label matched
exactly to a member by date, channel and metric. Year-end recall uses labels in the 90-day
window, while the full-year replay checks all five. Scenario truth and anomaly labels are
used only for validation.
