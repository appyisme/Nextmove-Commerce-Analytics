"""Load the eligible cohort and build approval-time features from allowlisted fields."""

import sqlite3
from contextlib import closing

import numpy as np
import pandas as pd

NUMERIC = (
    "price", "freight", "items", "promised_days", "approval_hours", "purchase_hour",
    "purchase_weekday", "purchase_month", "weight_g", "length_cm", "height_cm", "width_cm", "distance_km",
)
CATEGORICAL = ("category", "seller_state", "customer_state", "payment_type")
FEATURES = NUMERIC + CATEGORICAL


def source(raw, name, columns, **kwargs):
    return pd.read_csv(raw / f"olist_{name}_dataset.csv", usecols=columns, **kwargs)


def cohort(db):
    if not db.is_file():
        raise FileNotFoundError(f"Load Olist first: {db}")
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        return pd.read_sql_query("""
            SELECT m.order_id, m.late, d.delivered_at, d.purchased_at, d.estimated_at,
                   m.state AS customer_state, c.zip_prefix AS customer_zip
            FROM v_olist_order_metrics m
            JOIN olist_order_details d USING (order_id)
            JOIN olist_customers c ON c.customer_id = d.customer_id
            WHERE m.status = 'DELIVERED'
            ORDER BY d.purchased_at, m.order_id
        """, connection, parse_dates=["purchased_at", "estimated_at", "delivered_at"])


def order_inputs(db):
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        basket = pd.read_sql_query("""
            SELECT i.order_id, SUM(i.quantity * i.selling_price) AS price, SUM(i.quantity) AS items,
                   f.shipping_fee AS freight,
                   (SELECT payment_type FROM olist_payments p WHERE p.order_id = i.order_id
                    ORDER BY sequence LIMIT 1) AS payment_type
            FROM order_items i LEFT JOIN fees f USING (order_id) GROUP BY i.order_id
        """, connection)
        categories = pd.read_sql_query("SELECT sku AS product_id, category FROM products", connection)
    return basket, categories


def centroids(raw):
    prefix, lat, lon = "geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng"
    geo = source(raw, "geolocation", [prefix, lat, lon], dtype={prefix: str})
    geo = geo[geo[lat].between(-35, 6) & geo[lon].between(-75, -29)].drop_duplicates()
    return geo.groupby(geo[prefix].str.zfill(5))[[lat, lon]].mean().set_axis(["lat", "lon"], axis=1)


def route_distance(items, geo):
    seller = geo.reindex(items["seller_zip"].str.zfill(5)).to_numpy()
    buyer = geo.reindex(items["customer_zip"].str.zfill(5)).to_numpy()
    lat1, lon1 = np.radians(seller).T
    lat2, lon2 = np.radians(buyer).T
    angle = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 12742 * np.arcsin(np.sqrt(np.clip(angle, 0, 1)))


def line_features(raw, eligible, categories):
    dimensions = {f"product_{name}": name for name in ("weight_g", "length_cm", "height_cm", "width_cm")}
    products = source(raw, "products", ["product_id", *dimensions]).rename(columns=dimensions)
    sellers = source(raw, "sellers", ["seller_id", "seller_state", "seller_zip_code_prefix"],
                     dtype={"seller_zip_code_prefix": str}).rename(columns={"seller_zip_code_prefix": "seller_zip"})
    lines = source(raw, "order_items", ["order_id", "order_item_id", "product_id", "seller_id"])
    lines = (lines.merge(eligible[["order_id", "customer_zip"]], on="order_id", validate="many_to_one")
             .merge(products, how="left", on="product_id", validate="many_to_one")
             .merge(categories, how="left", on="product_id", validate="many_to_one")
             .merge(sellers, how="left", on="seller_id", validate="many_to_one"))
    geo_path = raw / "olist_geolocation_dataset.csv"
    lines["distance_km"] = route_distance(lines, centroids(raw)) if geo_path.is_file() else np.nan
    grouped = lines.sort_values("order_item_id").groupby("order_id")
    first = grouped.head(1).set_index("order_id")[["category", "seller_state"]]
    return grouped[[*dimensions.values(), "distance_km"]].mean().join(first).reset_index()


def feature_frame(db, raw, eligible):
    """Build predictors independently of labels, delivery dates and reviews."""
    inputs = eligible[["order_id", "purchased_at", "estimated_at", "customer_state", "customer_zip"]]
    approval = source(raw, "orders", ["order_id", "order_approved_at"], parse_dates=["order_approved_at"])
    basket, categories = order_inputs(db)
    frame = (inputs.merge(approval, how="left", on="order_id", validate="one_to_one")
             .merge(basket, how="left", on="order_id", validate="one_to_one")
             .merge(line_features(raw, inputs, categories), how="left", on="order_id", validate="one_to_one"))
    purchase = frame["purchased_at"]
    approved = frame["order_approved_at"].where(frame["order_approved_at"] >= purchase)
    frame["approval_hours"] = (approved - purchase).dt.total_seconds() / 3600
    frame["promised_days"] = (frame["estimated_at"] - purchase).dt.total_seconds() / 86400
    frame["purchase_hour"] = purchase.dt.hour
    frame["purchase_weekday"] = purchase.dt.day_of_week
    frame["purchase_month"] = purchase.dt.month
    frame[list(CATEGORICAL)] = frame[list(CATEGORICAL)].fillna("unknown")
    return frame.set_index("order_id")[list(FEATURES)].assign(
        decision_at=approved.fillna(purchase).to_numpy()
    )
