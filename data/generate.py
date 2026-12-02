"""Generate a full year of synthetic commerce data using only the standard library."""

import argparse
import csv
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from nextmove.commerce_calendar import is_festive

DATA_DIR = Path(__file__).resolve().parent
SCHEMA = DATA_DIR.parent / "sql" / "schema.sql"
START = date(2025, 1, 1)
END = date(2026, 1, 1)
DEFAULT_SEED = 42

# Channel, typical daily orders, conversion rate, COD share, commission rate.
CHANNELS = (
    ("website", 65, 0.031, 0.48, 0.00),
    ("amazon", 54, 0.069, 0.32, 0.14),
    ("flipkart", 38, 0.055, 0.44, 0.12),
)
WEEKDAY_FACTORS = (0.93, 0.88, 0.92, 0.98, 1.05, 1.20, 1.26)
CAMPAIGNS = {
    "website": (
        ("meta", "website-prospecting", 3100),
        ("google", "website-search", 2100),
    ),
    "amazon": (("amazon_ads", "amazon-sponsored", 2900),),
    "flipkart": (("google", "flipkart-search", 1450),),
}

# Date, channel, metric, label, multiplier.
ANOMALIES = (
    ("2025-02-12", "website", "sessions", "traffic_spike", 3.5),
    ("2025-04-17", "amazon", "ad_spend", "spend_spike", 4.0),
    ("2025-06-09", "flipkart", "orders", "order_drop", 0.20),
    ("2025-08-22", "website", "orders", "order_spike", 3.0),
    ("2025-11-19", "amazon", "sessions", "traffic_drop", 0.30),
)


def populate(db: sqlite3.Connection, rng: Random) -> list[tuple]:
    categories = ("Home", "Kitchen", "Stationery", "Accessories")
    products = []
    for number in range(1, 41):
        category = categories[(number - 1) // 10]
        mrp = rng.randrange(399, 2500, 50)
        cost = round(mrp * rng.uniform(0.32, 0.53), 2)
        products.append((f"SKU-{number:03d}", f"Synthetic {category} {number}", category, cost, mrp))
    db.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", products)

    anomalies = {
        (day, channel, metric): (label, multiplier)
        for day, channel, metric, label, multiplier in ANOMALIES
    }
    truth = []

    def inject(day, channel, metric, baseline):
        key = (day, channel, metric)
        if key not in anomalies:
            return baseline
        label, multiplier = anomalies[key]
        observed = (
            round(baseline * multiplier, 2)
            if metric == "ad_spend"
            else round(baseline * multiplier)
        )
        truth.append((*key, label, baseline, observed))
        return observed

    stock = {sku: rng.randint(130, 260) for sku, *_ in products}
    order_number = 0
    for offset in range((END - START).days):
        day = START + timedelta(days=offset)
        day_text = day.isoformat()
        festive = is_festive(day)
        demand = WEEKDAY_FACTORS[day.weekday()] * (1.95 if festive else 1.0)
        orders, items, fees, ads, sessions = [], [], [], [], []
        shipped = Counter()

        for channel, typical_orders, conversion, cod_share, commission_rate in CHANNELS:
            baseline_orders = round(typical_orders * demand * rng.uniform(0.84, 1.16))
            order_count = inject(day_text, channel, "orders", baseline_orders)
            visits = round(baseline_orders / conversion * rng.uniform(0.90, 1.10))
            visits = inject(day_text, channel, "sessions", visits)
            sessions.append((day_text, channel, visits))
            paid_clicks = 0
            attributed_orders = 0
            for platform, campaign, daily_budget in CAMPAIGNS[channel]:
                spend = round(daily_budget * demand * rng.uniform(0.86, 1.14), 2)
                spend = inject(day_text, channel, "ad_spend", spend)
                clicks = min(visits - paid_clicks, round(spend / rng.uniform(8, 15)))
                impressions = round(clicks / rng.uniform(0.012, 0.035))
                conversions = min(order_count - attributed_orders, round(clicks * conversion))
                ads.append(
                    (day_text, platform, channel, campaign, spend, impressions, clicks, conversions)
                )
                paid_clicks += clicks
                attributed_orders += conversions

            for _ in range(order_count):
                order_number += 1
                order_id = f"ORD-{order_number:07d}"
                is_cod = rng.random() < cod_share
                payment = "COD" if is_cod else "PREPAID"
                rto = 0.17 if is_cod else 0.025
                status = rng.choices(
                    ("DELIVERED", "CANCELLED", "RTO", "RETURNED"),
                    weights=(1 - 0.035 - rto - 0.055, 0.035, rto, 0.055),
                )[0]
                customer = f"SYN-{rng.randint(1, 24000):05d}"
                orders.append((order_id, channel, day_text, payment, status, None, customer))

                line_count = rng.choices((1, 2, 3), weights=(78, 19, 3))[0]
                subtotal = 0
                for sku, _, _, _, mrp in rng.sample(products, line_count):
                    quantity = rng.choices((1, 2, 3), weights=(91, 8, 1))[0]
                    discount = rng.uniform(0.16, 0.29) if festive else rng.uniform(0.02, 0.14)
                    price = round(mrp * (1 - discount), 2)
                    items.append((order_id, sku, quantity, price))
                    subtotal += quantity * price
                    if status == "DELIVERED":
                        shipped[sku] += quantity

                commission = subtotal * commission_rate if status == "DELIVERED" else 0
                shipping = {"CANCELLED": 0, "RTO": 110, "RETURNED": 125}.get(status, 65)
                handling = 12 + (18 if is_cod and status != "CANCELLED" else 0)
                fees.append((order_id, round(commission, 2), shipping, handling))

        db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", orders)
        db.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?)", items)
        db.executemany("INSERT INTO fees VALUES (?, ?, ?, ?)", fees)
        db.executemany("INSERT INTO ad_spend VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ads)
        db.executemany("INSERT INTO sessions VALUES (?, ?, ?)", sessions)
        for sku, units in stock.items():
            if units < shipped[sku]:
                units += 240
            stock[sku] = units - shipped[sku]
        if offset % 7 == 0:
            db.executemany(
                "INSERT INTO inventory_snapshots VALUES (?, ?, ?)",
                ((day_text, sku, units) for sku, units in stock.items()),
            )

    return truth


def generate(seed: int = DEFAULT_SEED, output_dir: Path = DATA_DIR) -> None:
    """Build both outputs in a staging directory before replacing the previous files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as staging:
        database = Path(staging) / "nextmove.db"
        labels = Path(staging) / "anomalies_truth.csv"
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            truth = populate(db, Random(seed))
        with labels.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("date", "channel", "metric", "label", "baseline", "observed"))
            writer.writerows(truth)
        database.replace(output_dir / database.name)
        labels.replace(output_dir / labels.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate(parser.parse_args().seed)
