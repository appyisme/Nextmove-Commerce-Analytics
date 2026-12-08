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

from nextmove.commerce_calendar import (
    DEFAULT_PROMO_CALENDAR,
    PromoCalendar,
    is_festive,
    load_promo_calendar,
)

DATA_DIR = Path(__file__).resolve().parent
SCHEMA = DATA_DIR.parent / "sql" / "schema.sql"
START = date(2025, 1, 1)
END = date(2026, 1, 1)
DEFAULT_SEED = 42
HOLDOUT_SEED = 73
TRANSFER_SEED = 101
FINAL_HOLDOUT_SEED = 202
PINCODE_PREFIXES = ("910", "911", "912", "913", "914", "915", "916", "917")
BASE_COD_RTO = 0.17


def planted_scenarios(seed):
    """Return the intentional interventions for the reference and held-out designs."""
    if seed == DEFAULT_SEED:
        return ("flipkart", date(2025, 11, 24), 950), {"911": 0.53, "916": 0.60}
    if seed == TRANSFER_SEED:
        return ("website", date(2025, 11, 17), 1120), {"910": 0.43, "914": 0.49, "915": 0.34}
    if seed == FINAL_HOLDOUT_SEED:
        return ("flipkart", date(2025, 12, 1), 1025), {"913": 0.48, "915": 0.55}
    return ("amazon", date(2025, 12, 1), 1050), {"912": 0.47, "917": 0.57}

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
TRANSFER_ANOMALIES = (
    ("2025-02-06", "website", "sessions", "traffic_spike", 2.45),
    ("2025-05-12", "flipkart", "orders", "order_drop", 0.58),
    ("2025-07-14", "amazon", "ad_spend", "spend_spike", 2.10),
    ("2025-10-06", "website", "orders", "order_spike", 1.55),
    ("2025-12-04", "amazon", "sessions", "traffic_drop", 0.50),
)
FINAL_HOLDOUT_ANOMALIES = (
    ("2025-03-03", "amazon", "sessions", "traffic_spike", 2.70),
    ("2025-04-24", "website", "orders", "order_drop", 0.42),
    ("2025-06-30", "flipkart", "orders", "order_spike", 1.80),
    ("2025-09-16", "amazon", "ad_spend", "spend_spike", 1.60),
    ("2025-11-27", "amazon", "sessions", "traffic_drop", 0.45),
)


def populate(db: sqlite3.Connection, seed: int, calendar: PromoCalendar) -> list[tuple]:
    rng = Random(seed)
    location_rng = Random(seed ^ 0xC0D)
    (loss_channel, loss_start, surcharge), high_rto = planted_scenarios(seed)
    categories = ("Home", "Kitchen", "Stationery", "Accessories")
    products = []
    for number in range(1, 41):
        category = categories[(number - 1) // 10]
        mrp = rng.randrange(399, 2500, 50)
        cost = round(mrp * rng.uniform(0.32, 0.53), 2)
        products.append((f"SKU-{number:03d}", f"Synthetic {category} {number}", category, cost, mrp))
    db.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", products)

    design = {TRANSFER_SEED: TRANSFER_ANOMALIES,
              FINAL_HOLDOUT_SEED: FINAL_HOLDOUT_ANOMALIES}.get(seed, ANOMALIES)
    anomalies = {
        (day, channel, metric): (label, multiplier)
        for day, channel, metric, label, multiplier in design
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
    realised_uplift = 1.82 if seed == FINAL_HOLDOUT_SEED else 1.95
    for offset in range((END - START).days):
        day = START + timedelta(days=offset)
        day_text = day.isoformat()
        festive = is_festive(day, calendar)
        demand = WEEKDAY_FACTORS[day.weekday()] * (realised_uplift if festive else 1.0)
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
                prefix = location_rng.choice(PINCODE_PREFIXES)
                pincode = f"{prefix}{location_rng.randrange(1000):03d}"
                rto = high_rto.get(prefix, BASE_COD_RTO) if is_cod else 0.025
                status = rng.choices(
                    ("DELIVERED", "CANCELLED", "RTO", "RETURNED"),
                    weights=(1 - 0.035 - rto - 0.055, 0.035, rto, 0.055),
                )[0]
                customer = f"SYN-{rng.randint(1, 24000):05d}"
                orders.append((order_id, channel, day_text, payment, status, pincode, customer))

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
                if channel == loss_channel and day >= loss_start and status == "DELIVERED":
                    handling += surcharge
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


def generate(
    seed: int = DEFAULT_SEED, output_dir: Path = DATA_DIR, promo_calendar: Path | None = None,
) -> None:
    """Stage the database and both truth files before replacing the previous outputs."""
    if promo_calendar is None:
        promo_calendar = (DATA_DIR / f"seed{seed}" / "promo_calendar.csv"
                          if seed in {TRANSFER_SEED, FINAL_HOLDOUT_SEED} else DEFAULT_PROMO_CALENDAR)
    calendar = load_promo_calendar(promo_calendar)
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as staging:
        database = Path(staging) / "nextmove.db"
        labels = Path(staging) / "anomalies_truth.csv"
        scenarios = Path(staging) / "scenarios_truth.csv"
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            truth = populate(db, seed, calendar)
        with labels.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("date", "channel", "metric", "label", "baseline", "observed"))
            writer.writerows(truth)
        (channel, start, fee), clusters = planted_scenarios(seed)
        last_day = END - timedelta(days=1)
        with scenarios.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("seed", "type", "entity", "start", "end", "parameter",
                             "baseline", "planted"))
            writer.writerow((seed, "loss_making_spend", channel, start, last_day,
                             "extra_fee_per_delivered_order_inr", 0, fee))
            for prefix, rate in clusters.items():
                writer.writerow((seed, "cod_tightening", prefix, START, last_day,
                                 "cod_rto_probability", BASE_COD_RTO, rate))
        for output in (database, labels, scenarios):
            output.replace(output_dir / output.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--promo-calendar", type=Path)
    args = parser.parse_args()
    generate(args.seed, args.output_dir, args.promo_calendar)
