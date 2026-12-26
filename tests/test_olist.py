import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.components import money
from app.olist_page import DATA_NOTE, read_olist
from nextmove.connectors.base import ValidationError
from nextmove.connectors.olist import FILES, OlistAdapter

FIXTURES = Path(__file__).with_name("fixtures") / "olist"


@pytest.fixture
def files():
    return {name: (FIXTURES / name).read_bytes() for name in FILES.values()}


def test_olist_load_maps_fields_and_calculates_supported_sql_kpis(files, tmp_path):
    path = tmp_path / "olist.db"
    adapter = OlistAdapter()
    report = adapter.load(files, path)
    initial = path.read_bytes()
    assert adapter.load(dict(reversed(list(files.items()))), path) == report
    assert path.read_bytes() == initial
    assert report.rows_read["orders"] == 8
    assert report.rows_loaded["orders"] == 4
    assert report.rows_loaded["order_items"] == 5
    assert report.skipped == {
        "orders": {
            "Delivered order has no item rows": 1, "Excluded status: shipped": 1,
            "Missing customer": 1, "Order item refers to a missing product": 1,
        },
        "order_items": {"Order not loaded or absent": 1},
        "order_payments": {"Order not loaded or absent": 1},
        "order_reviews": {"Order not loaded or absent": 1},
    }
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT * FROM orders ORDER BY order_id").fetchall() == [
            ("c1", "olist", "2025-01-01", None, "CANCELLED", "01234", "buyer_a"),
            ("d1", "olist", "2025-01-01", "PREPAID", "DELIVERED", "01234", "buyer_a"),
            ("d2", "olist", "2025-01-01", "PREPAID", "DELIVERED", "12345", "buyer_a"),
            ("d3", "olist", "2025-01-02", "PREPAID", "DELIVERED", "98765", "buyer_b"),
        ]
        assert db.execute("SELECT * FROM order_items WHERE order_id='d1' ORDER BY sku").fetchall() == [
            ("d1", "p1", 2, 15.0), ("d1", "p2", 1, 70.0),
        ]
        assert db.execute("SELECT * FROM products ORDER BY sku").fetchall() == [
            ("p1", "p1", "cat_a", None, None), ("p2", "p2", None, None, None),
        ]
        assert db.execute("SELECT * FROM fees WHERE order_id='d1'").fetchone() == (
            "d1", None, 8, None,
        )
        assert db.execute("SELECT * FROM olist_payments WHERE order_id='d1' ORDER BY sequence"
                          ).fetchall() == [("d1", 1, "credit_card", 100), ("d1", 2, "voucher", 8)]
        assert db.execute("SELECT state FROM olist_customers WHERE customer_id='c3'").fetchone() == ("RJ",)
        assert db.execute("SELECT * FROM olist_reviews WHERE order_id='d2'").fetchone() == ("d2", "review_a", 5)
        for table in ("ad_spend", "sessions", "inventory_snapshots"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)

    currency, results = read_olist(path)
    assert currency == "BRL"
    metrics = results["kpis"].iloc[0]
    assert (metrics.orders, metrics.net_revenue, metrics.aov) == (4, 300, 100)
    assert (metrics.cancellation_rate, metrics.delivery_days, metrics.late_delivery_rate) == (0.25, 3, 0.5)
    assert metrics.late_delivery_sample == 2
    assert metrics.repeat_purchase_rate == 0.5
    assert metrics.roas is None and metrics.contribution_margin is None
    assert results["reviews"].values.tolist() == [[4, 2], [5, 1]]
    assert results["categories"].values.tolist() == [["Uncategorised", 220], ["cat_a", 80]]
    assert results["states"].values.tolist() == [["RJ", 150], ["SP", 150]]


@pytest.mark.parametrize(("table", "transform", "message"), [
    ("orders", lambda _: None, "Missing files"),
    ("products", lambda data: data.replace(b"product_category_name", b"missing"), "missing columns"),
    ("order_items", lambda data: data.replace(b",10,2", b",invalid,2"), "price: expected"),
    ("orders", lambda data: data.replace(b"2025-01-01", b"2025-99-99"), "order_purchase_timestamp"),
    ("order_payments", lambda data: data + data.splitlines()[1] + b"\n", "duplicate key"),
    ("order_reviews", lambda data: data.replace(b"review_a,4", b"review_a,6"), "review score"),
])
def test_olist_validation_is_explicit_and_does_not_publish(files, tmp_path, table, transform, message):
    filename = FILES[table]
    transformed = transform(files.pop(filename))
    if transformed is not None:
        files[filename] = transformed
    path = tmp_path / "olist.db"
    with pytest.raises(ValidationError, match=message):
        OlistAdapter().load(files, path)
    assert not path.exists()


def test_missing_view_and_synthetic_database_protection(files, tmp_path):
    synthetic = tmp_path / "nextmove.db"
    schema = FIXTURES.parents[2] / "sql" / "schema.sql"
    with closing(sqlite3.connect(synthetic)) as db:
        db.executescript(schema.read_text(encoding="utf-8"))
    original = synthetic.read_bytes()
    with pytest.raises(ValidationError, match="existing Olist database"):
        OlistAdapter().load(files, synthetic)
    olist = tmp_path / "olist.db"
    OlistAdapter().load(files, olist)
    assert synthetic.read_bytes() == original
    with closing(sqlite3.connect(olist)) as db:
        db.execute("DROP VIEW v_olist_reviews")
    with pytest.raises(ValidationError, match="required table or view"):
        read_olist(olist)
    with pytest.raises(ValidationError, match="required table or view"):
        read_olist(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_brl_money_format():
    assert money(1234.56, currency="BRL") == "R$ 1.234,56"
    assert money(-19.3, currency="BRL") == "−R$ 19,30"
    assert money(1234, currency="INR") == "₹1,234"


def _render_real_data():
    from app.olist_page import real_data_page

    real_data_page()


def test_real_data_upload_displays_import_counts_and_brl(files, monkeypatch):
    class Upload(BytesIO):
        def __init__(self, name, payload):
            super().__init__(payload)
            self.name = name

    monkeypatch.setattr("app.olist_page.st.file_uploader",
                        lambda *_args, **_kwargs: [Upload(name, payload) for name, payload in files.items()])
    app = AppTest.from_function(_render_real_data).run()
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert any(DATA_NOTE in item.body for item in app.get("html"))
    assert any("4 orders loaded · 4 orders skipped" in item.value for item in app.markdown)
    metrics = {item.label: item.value for item in app.metric}
    assert metrics["Net revenue"] == "R$ 300,00"
    assert metrics["Average order value"] == "R$ 100,00"
    assert "Contribution margin" not in metrics and "ROAS" not in metrics
    assert all("₹" not in item.body for item in app.get("html"))
