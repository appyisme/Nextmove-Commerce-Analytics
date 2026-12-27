"""Import the six Olist commerce CSVs into an isolated SQLite dataset."""

import argparse
import csv
import io
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from nextmove.connectors.base import BaseAdapter, ImportSummary, ValidationError

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "sql" / "olist.sql"
FILES = {
    table: f"olist_{table}_dataset.csv"
    for table in ("orders", "order_items", "order_payments", "products", "customers", "order_reviews")
}
REQUIRED = {
    "orders": (
        "order_id", "customer_id", "order_status", "order_purchase_timestamp",
        "order_delivered_customer_date", "order_estimated_delivery_date",
    ),
    "order_items": ("order_id", "order_item_id", "product_id", "price", "freight_value"),
    "order_payments": ("order_id", "payment_sequential", "payment_type", "payment_value"),
    "products": ("product_id", "product_category_name"),
    "customers": ("customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_state"),
    "order_reviews": ("order_id", "review_id", "review_score"),
}
STATUSES = {
    "delivered": "DELIVERED", "canceled": "CANCELLED", "cancelled": "CANCELLED",
}
EXCLUDED_STATUSES = {"created", "approved", "invoiced", "processing", "shipped", "unavailable"}
PREPAID = {"credit_card", "debit_card", "boleto", "voucher"}


def _identifier(value: str) -> str:
    if not value:
        raise ValueError("expected a non-empty identifier")
    return value


def _positive_int(value: str) -> int:
    result = int(value)
    if not 0 < result <= 2**63 - 1:
        raise ValueError("expected a positive integer")
    return result


def _score(value: str) -> int:
    result = _positive_int(value)
    if result > 5:
        raise ValueError("expected a review score from 1 to 5")
    return result


def _amount(value: str) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("expected a non-negative monetary amount") from None
    if not result.is_finite() or not 0 <= result <= Decimal("999999999999.99"):
        raise ValueError("expected a finite, non-negative monetary amount")
    return result


def _timestamp(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}", value):
        raise ValueError("expected YYYY-MM-DD HH:MM:SS")
    return datetime.fromisoformat(value).isoformat(sep=" ")


def _optional_timestamp(value: str) -> str | None:
    return _timestamp(value) if value else None


def _zip_prefix(value: str) -> str:
    if not re.fullmatch(r"[0-9]{1,5}", value):
        raise ValueError("expected a Brazilian postcode prefix of up to five digits")
    return value.zfill(5)


def _state(value: str) -> str:
    if not re.fullmatch(r"[A-Z]{2}", value):
        raise ValueError("expected a two-letter customer state code")
    return value


def _status(value: str) -> str:
    if value not in STATUSES and value not in EXCLUDED_STATUSES:
        raise ValueError("unrecognised Olist order status")
    return value


def _payment(value: str) -> str:
    if value not in PREPAID and value != "not_defined":
        raise ValueError("unrecognised Olist payment type")
    return value


PARSERS = {
    "order_status": _status, "order_purchase_timestamp": _timestamp,
    "order_delivered_customer_date": _optional_timestamp,
    "order_estimated_delivery_date": _optional_timestamp,
    "order_item_id": _positive_int, "payment_sequential": _positive_int,
    "price": _amount, "freight_value": _amount, "payment_value": _amount,
    "payment_type": _payment, "customer_zip_code_prefix": _zip_prefix,
    "customer_state": _state, "review_score": _score,
    "product_category_name": lambda value: value or None,
}
KEYS = {
    "orders": 1, "order_items": 2, "order_payments": 2,
    "products": 1, "customers": 1, "order_reviews": 2,
}


def _read(table: str, content: bytes) -> list[tuple]:
    filename = FILES[table]
    required = REQUIRED[table]
    keys = set()
    rows = []
    try:
        with io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file, strict=True)
            header = reader.fieldnames or []
            if len(header) != len(set(header)):
                raise ValidationError(f"{filename}: duplicate column names.")
            missing = set(required) - set(header)
            if missing:
                raise ValidationError(f"{filename}: missing columns {', '.join(sorted(missing))}.")
            for raw in reader:
                if None in raw or any(value is None for value in raw.values()):
                    raise ValidationError(f"{filename}, line {reader.line_num}: malformed CSV row.")
                values = []
                for column in required:
                    try:
                        values.append(PARSERS.get(column, _identifier)(raw[column].strip()))
                    except ValueError as exc:
                        raise ValidationError(
                            f"{filename}, line {reader.line_num}, {column}: {exc}."
                        ) from exc
                key = tuple(values[:KEYS[table]])
                if key in keys:
                    raise ValidationError(f"{filename}, line {reader.line_num}: duplicate key {key}.")
                keys.add(key)
                rows.append(tuple(values))
    except (UnicodeError, csv.Error) as exc:
        raise ValidationError(f"{filename}: expected a valid UTF-8 CSV.") from exc
    return rows


def _check_destination(path: Path) -> None:
    if not path.exists():
        return
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            metadata = db.execute("SELECT source, currency FROM dataset_metadata").fetchall()
    except sqlite3.Error:
        metadata = []
    if metadata != [("olist", "BRL")]:
        raise ValidationError("Choose a new SQLite file or an existing Olist database.")


def _populate(db: sqlite3.Connection, tables: dict[str, list[tuple]]) -> ImportSummary:
    skips: dict[str, Counter] = defaultdict(Counter)
    products = dict(tables["products"])
    customers = {row[0]: row[1:] for row in tables["customers"]}
    usable_items = Counter()
    incomplete = set()
    for order, _, sku, _, _ in tables["order_items"]:
        if sku in products:
            usable_items[order] += 1
        else:
            incomplete.add(order)

    prepaid_orders = {
        order for order, _, kind, _ in tables["order_payments"] if kind in PREPAID
    }
    orders = []
    details = []
    for order, customer, status, purchased, delivered, estimated in tables["orders"]:
        if status not in STATUSES:
            skips["orders"][f"Excluded status: {status}"] += 1
        elif customer not in customers:
            skips["orders"]["Missing customer"] += 1
        elif order in incomplete:
            skips["orders"]["Order item refers to a missing product"] += 1
        elif status == "delivered" and not usable_items[order]:
            skips["orders"]["Delivered order has no item rows"] += 1
        else:
            buyer, postcode, _ = customers[customer]
            payment = "PREPAID" if order in prepaid_orders else None
            orders.append((order, "olist", purchased[:10], payment, STATUSES[status], postcode, buyer))
            details.append((order, customer, purchased, delivered, estimated))

    accepted = {row[0] for row in orders}

    def linked(table):
        for row in tables[table]:
            if row[0] in accepted:
                yield row
            else:
                skips[table]["Order not loaded or absent"] += 1

    basket: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    freight: dict[str, Decimal] = defaultdict(Decimal)
    for order, _, sku, price, shipping in linked("order_items"):
        basket[order, sku].append(price)
        freight[order] += shipping

    db.executemany("INSERT INTO products VALUES (?, ?, ?, NULL, NULL)",
                   ((sku, sku, category) for sku, category in products.items()))
    db.executemany("INSERT INTO olist_customers VALUES (?, ?, ?, ?)", tables["customers"])
    db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", orders)
    db.executemany("INSERT INTO olist_order_details VALUES (?, ?, ?, ?, ?)", details)
    db.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?)",
                   ((order, sku, len(prices), float(sum(prices) / len(prices)))
                    for (order, sku), prices in basket.items()))
    db.executemany("INSERT INTO fees VALUES (?, NULL, ?, NULL)",
                   ((order, float(shipping)) for order, shipping in freight.items()))
    db.executemany("INSERT INTO olist_payments VALUES (?, ?, ?, ?)",
                   ((order, sequence, kind, float(value))
                    for order, sequence, kind, value in linked("order_payments")))
    db.executemany("INSERT INTO olist_reviews VALUES (?, ?, ?)", linked("order_reviews"))

    counts = {table: len(rows) for table, rows in tables.items()}
    return ImportSummary(
        counts,
        {table: count - sum(skips[table].values()) for table, count in counts.items()},
        {table: dict(sorted(reasons.items())) for table, reasons in skips.items() if reasons},
    )


class OlistAdapter(BaseAdapter):
    def load(self, files: Mapping[str, bytes], destination: Path) -> ImportSummary:
        missing = sorted(set(FILES.values()) - files.keys())
        if missing:
            raise ValidationError(f"Missing files: {', '.join(missing)}.")
        destination = destination.resolve()
        _check_destination(destination)
        tables = {table: _read(table, files[name]) for table, name in FILES.items()}
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as temporary:
            staged = Path(temporary) / "olist.db"
            with closing(sqlite3.connect(staged)) as db, db:
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript(SCHEMA.read_text(encoding="utf-8"))
                summary = _populate(db, tables)
            staged.replace(destination)
        return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Directory containing the six input CSVs")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "olist.db")
    args = parser.parse_args()
    try:
        files = {name: (args.directory / name).read_bytes()
                 for name in FILES.values() if (args.directory / name).is_file()}
        summary = OlistAdapter().load(files, args.output)
    except (ValidationError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")
    for table in FILES:
        print(f"{table}: {summary.rows_loaded[table]} loaded / {summary.rows_read[table]} read")
        for reason, count in summary.skipped[table].items():
            print(f"  {count} skipped · {reason}")


if __name__ == "__main__":
    main()
