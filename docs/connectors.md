# Olist connector

The connector accepts the six CSVs from the [Brazilian E-Commerce Public Dataset
by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce). The
repository includes invented test fixtures. Keep downloaded files in an ignored
local directory such as `data/raw/olist`.

Open **Real data** in Streamlit, select the six CSVs together and choose **Load
Olist data**. The app creates a temporary SQLite file for the import and keeps
the resulting aggregate tables in the current Streamlit session. For a local
database that persists after the command ends, run the following from the repo
root.

```powershell
python -m nextmove.connectors.olist data/raw/olist --output data/olist.db
```

The destination can be a new file or a database previously created by this
adapter. Validation completes before a staging database is published. Both
entry points report the number of rows read, loaded and skipped, with counts
by reason. The published dataset is stored separately from the synthetic database.

## Source mappings

| CSV | Required source fields and mapping |
| --- | --- |
| `olist_orders_dataset.csv` | `order_id` is the unified key. The channel is `olist`. `order_purchase_timestamp` provides the order date and is retained with `order_delivered_customer_date` and `order_estimated_delivery_date` in the order details table. `customer_id` joins the customer file. |
| `olist_order_items_dataset.csv` | The source key is `(order_id, order_item_id)`. `product_id` becomes SKU. Each line counts as one unit. For repeated SKUs in one order, quantity is the number of lines and selling price is the mean line `price`, preserving the basket total. Sum `freight_value` across item lines for the order's shipping fee. |
| `olist_order_payments_dataset.csv` | Retain `order_id`, `payment_sequential`, `payment_type` and `payment_value`. Use the payment method to derive the unified mode. Merchandise revenue comes from item prices. |
| `olist_products_dataset.csv` | Use `product_id` for SKU and as the display fallback for product name. Retain `product_category_name` in Portuguese. Blank categories appear as Uncategorised in the revenue view. Unit cost and MRP are unknown. |
| `olist_customers_dataset.csv` | Join on the per-order `customer_id`. Use `customer_unique_id` as the unified buyer ID for repeat purchase. Store `customer_zip_code_prefix` as a five-digit string, preserving leading zeros, and use `customer_state` for state reporting. |
| `olist_order_reviews_dataset.csv` | Keep `order_id`, `review_id` and `review_score`. The review key is the order and review pair. Reusing a review ID across different orders is allowed. Review text and contact or location details beyond the postcode prefix and state are omitted. |

The mapping ignores source columns outside this table, including seller
identifiers, product measurements and payment instalments. It preserves source
timestamps as local wall-clock values at second precision.

### Status, payment and missing data

- Map `delivered` to `DELIVERED` and `canceled` or `cancelled` to
  `CANCELLED`. Exclude `created`, `approved`, `invoiced`, `processing`,
  `shipped` and `unavailable`, recording each status separately. Cancellation
  rates use the resulting delivered-or-cancelled cohort.
- Credit card, debit card, boleto and voucher map to the unified `PREPAID`
  bucket. This records a known non-COD method, with no assertion about payment
  timing. A split payment is prepaid when any known method is present. Missing
  payments and orders with only `not_defined` have a SQL `NULL` payment
  mode. The source type and amounts remain available in `olist_payments`.
- Skip orders with a missing customer, items that refer to a missing product
  or a delivered status with no items. Retain cancelled orders without items.
  Skip items, payments and reviews whose parent order was omitted or absent.
  Report one reason per skipped row. Item counts refer to source rows accepted
  before consolidating identical SKUs.
- Abort the import for missing files or required columns, malformed or
  non-UTF-8 CSVs, duplicate source keys and wrong field types. Validate all
  input rows before loading. Blank delivery and estimated timestamps are
  allowed, and the timing KPIs exclude them from the relevant denominators.

## Currency and KPI definitions

The [connector schema](../sql/olist.sql) uses the unified table names and
keys. Its product costs, MRP, commission and other fees can hold SQL `NULL`.
Freight is the value recorded on the item and serves as shipping fee.
It does not represent a measured logistics cost. A cancellation with no
items has no freight row. Keep ad spend, sessions and inventory tables empty.
The source provides no COD, RTO, COGS or marketplace commission. The real KPI
view returns SQL `NULL` for ROAS and contribution margin, and the app labels
them as unavailable. The dataset metadata records `BRL`, and the page formats
money as Brazilian reais. Synthetic databases use `INR`.

| Metric | SQL definition |
| --- | --- |
| Orders | Count loaded deliveries and cancellations. |
| Net revenue | Sum delivered merchandise item prices. Freight and payment totals are excluded. This measures item sales, with no separate refunds or tax adjustment. |
| AOV | Average merchandise revenue across delivered orders. |
| Cancellation rate | Cancelled orders divided by loaded orders. |
| Average delivery time | Mean elapsed days from purchase to delivery for delivered orders with a valid delivery timestamp on or after purchase. |
| Late-delivery rate | Share of eligible delivered orders whose delivery calendar date follows the promised calendar date. Delivery later on the promised date is on time. The denominator requires usable actual and estimated dates on or after purchase. |
| Review distribution | Number of review rows by score across the loaded order cohort. Multiple reviews of one order can contribute. |
| Revenue by category and state | Delivered merchandise revenue by product category or the order customer's state. |
| Repeat-purchase rate | Buyers with at least two delivered orders divided by all buyers with at least one delivered order. This uses the stable buyer ID and only the uploaded observation window. |

The actual counts depend on the uploaded file versions and join coverage.
Use the **Import summary** for the exact loaded and skipped order counts for
your files.

## Dataset attribution

Source is the [Brazilian E-Commerce Public Dataset by Olist on Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce).
See the dataset's Kaggle page for its licence terms. NextMove never redistributes
the real source data. The repository includes invented test fixtures and
publishes aggregate evaluation results.
