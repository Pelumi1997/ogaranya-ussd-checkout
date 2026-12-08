"""Database schema and startup records."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS merchants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    notification_msisdn TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    title TEXT NOT NULL,
    unit_kobo INTEGER NOT NULL CHECK(unit_kobo > 0),
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    msisdn TEXT NOT NULL,
    state TEXT NOT NULL,
    product_id INTEGER,
    quantity INTEGER,
    last_response TEXT NOT NULL,
    provider_path TEXT NOT NULL DEFAULT '[]',
    cart_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS session_requests (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    request_id TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY(session_id, request_id)
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    order_ref TEXT NOT NULL UNIQUE,
    merchant_id TEXT NOT NULL REFERENCES merchants(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    msisdn TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 20),
    amount_kobo INTEGER NOT NULL CHECK(amount_kobo > 0),
    status TEXT NOT NULL CHECK(status IN ('PENDING_PAYMENT', 'PAID', 'PAYMENT_FAILED')),
    payment_ref TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id TEXT NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 20),
    unit_kobo INTEGER NOT NULL CHECK(unit_kobo > 0),
    amount_kobo INTEGER NOT NULL CHECK(amount_kobo > 0),
    PRIMARY KEY(order_id, product_id)
);
CREATE TABLE IF NOT EXISTS payment_intents (
    payment_ref TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
    amount_kobo INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PENDING_PAYMENT', 'PAID', 'PAYMENT_FAILED')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payment_events (
    event_id TEXT PRIMARY KEY,
    payment_ref TEXT NOT NULL REFERENCES payment_intents(payment_ref),
    payload_hash TEXT NOT NULL,
    requested_status TEXT NOT NULL,
    processing_result TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS exceptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(id),
    recipient TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    message TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'QUEUED',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(order_id, recipient, event_kind)
);
CREATE INDEX IF NOT EXISTS idx_orders_msisdn ON orders(msisdn);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(delivery_status);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 10000")
    return con


def initialize(path: Path) -> None:
    with connect(path) as con:
        con.executescript(SCHEMA)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
        if "cart_json" not in columns:
            con.execute("ALTER TABLE sessions ADD COLUMN cart_json TEXT NOT NULL DEFAULT '[]'")
        # Older orders contain one product directly on the order row.
        con.execute(
            "INSERT OR IGNORE INTO order_items "
            "(order_id, product_id, quantity, unit_kobo, amount_kobo) "
            "SELECT id, product_id, quantity, amount_kobo / quantity, amount_kobo FROM orders"
        )
        con.execute(
            "INSERT OR IGNORE INTO merchants(id, name, notification_msisdn) VALUES (?, ?, ?)",
            ("demo-shop", "Ogaranya Test Merchant", "+2348090000000"),
        )
        sample = [
            (1, "demo-shop", "Rice, 2kg", 750000),
            (2, "demo-shop", "Palm oil, 1L", 420000),
            (3, "demo-shop", "Beans, 1kg", 310000),
        ]
        con.executemany(
            "INSERT OR IGNORE INTO products(id, merchant_id, title, unit_kobo) VALUES (?, ?, ?, ?)",
            sample,
        )


@contextmanager
def transaction(path: Path):
    con = connect(path)
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
