"""SQLite persistence layer for ServeNova."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .models import money, utc_now_iso

DEFAULT_DB_PATH = Path(os.environ.get("SERVENOVA_DB", "servenova.sqlite3"))

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    legal_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restaurants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER REFERENCES companies(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    currency TEXT NOT NULL DEFAULT 'USD'
);

CREATE TABLE IF NOT EXISTS branches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    code TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'UTC',
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (company_id, code)
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'captain', 'cashier', 'kitchen_staff')),
    api_token TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dining_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    status TEXT NOT NULL CHECK (status IN ('available', 'seated', 'reserved', 'cleaning')),
    UNIQUE (branch_id, name)
);

CREATE TABLE IF NOT EXISTS menu_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 1,
    UNIQUE (branch_id, name)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    table_id INTEGER REFERENCES dining_tables(id) ON DELETE SET NULL,
    guest_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'preparing', 'ready', 'served', 'paid', 'cancelled')),
    subtotal TEXT NOT NULL DEFAULT '0.00',
    tax TEXT NOT NULL DEFAULT '0.00',
    total TEXT NOT NULL DEFAULT '0.00',
    discount_total TEXT NOT NULL DEFAULT '0.00',
    cgst TEXT NOT NULL DEFAULT '0.00',
    sgst TEXT NOT NULL DEFAULT '0.00',
    payment_mode TEXT CHECK (payment_mode IN ('cash', 'upi', 'card')),
    kot_status TEXT NOT NULL DEFAULT 'pending' CHECK (kot_status IN ('pending', 'preparing', 'ready', 'served')),
    hold_reason TEXT,
    inventory_deducted INTEGER NOT NULL DEFAULT 0,
    customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    item_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price TEXT NOT NULL,
    line_total TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    table_id INTEGER REFERENCES dining_tables(id) ON DELETE SET NULL,
    guest_name TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size > 0),
    starts_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('booked', 'seated', 'cancelled', 'completed'))
);

CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    unit TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 0,
    par_level REAL NOT NULL DEFAULT 0,
    cost_per_unit TEXT NOT NULL DEFAULT '0.00',
    UNIQUE (branch_id, name)
);

CREATE TABLE IF NOT EXISTS menu_item_ingredients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
    inventory_item_id INTEGER NOT NULL REFERENCES inventory_items(id) ON DELETE CASCADE,
    quantity_required REAL NOT NULL CHECK (quantity_required > 0),
    UNIQUE (menu_item_id, inventory_item_id)
);

CREATE TABLE IF NOT EXISTS order_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    bill_name TEXT NOT NULL DEFAULT 'Bill 1',
    payment_mode TEXT NOT NULL CHECK (payment_mode IN ('cash', 'upi', 'card')),
    amount TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS vendors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    contact_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (branch_id, name)
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    branch_id INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
    vendor_id INTEGER NOT NULL REFERENCES vendors(id),
    status TEXT NOT NULL CHECK (status IN ('draft', 'ordered', 'received', 'cancelled')),
    subtotal TEXT NOT NULL DEFAULT '0.00',
    expected_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS purchase_order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    inventory_item_id INTEGER NOT NULL REFERENCES inventory_items(id),
    quantity REAL NOT NULL CHECK (quantity > 0),
    unit_cost TEXT NOT NULL,
    line_total TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    loyalty_points INTEGER NOT NULL DEFAULT 0,
    total_spend TEXT NOT NULL DEFAULT '0.00',
    visits INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (company_id, phone)
);

CREATE TABLE IF NOT EXISTS loyalty_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    points INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (company_id, branch_id, key)
);
"""

SEED_TOKENS = {
    "owner": "dev-owner-token",
    "captain": "dev-captain-token",
    "cashier": "dev-cashier-token",
    "kitchen_staff": "dev-kitchen-token",
}


def dict_factory(cursor: sqlite3.Cursor, row: sqlite3.Row) -> dict[str, Any]:
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


class Database:
    """Small repository wrapper around SQLite connections."""

    def __init__(self, path: str | Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterable[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = dict_factory
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            self._migrate_existing_schema(connection)
            count = connection.execute("SELECT COUNT(*) AS count FROM companies").fetchone()["count"]
            if count == 0:
                self._seed(connection)

    def _migrate_existing_schema(self, connection: sqlite3.Connection) -> None:
        self._add_column(connection, "restaurants", "company_id", "INTEGER REFERENCES companies(id) ON DELETE CASCADE")
        for table in ("dining_tables", "menu_items", "orders", "reservations", "inventory_items"):
            self._add_column(connection, table, "branch_id", "INTEGER REFERENCES branches(id) ON DELETE CASCADE")
        self._add_column(connection, "orders", "created_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL")
        self._add_column(connection, "orders", "discount_total", "TEXT NOT NULL DEFAULT '0.00'")
        self._add_column(connection, "orders", "cgst", "TEXT NOT NULL DEFAULT '0.00'")
        self._add_column(connection, "orders", "sgst", "TEXT NOT NULL DEFAULT '0.00'")
        self._add_column(connection, "orders", "payment_mode", "TEXT CHECK (payment_mode IN ('cash', 'upi', 'card'))")
        self._add_column(connection, "orders", "kot_status", "TEXT NOT NULL DEFAULT 'pending' CHECK (kot_status IN ('pending', 'preparing', 'ready', 'served'))")
        self._add_column(connection, "orders", "hold_reason", "TEXT")
        self._add_column(connection, "orders", "inventory_deducted", "INTEGER NOT NULL DEFAULT 0")
        self._add_column(connection, "orders", "customer_id", "INTEGER REFERENCES customers(id) ON DELETE SET NULL")
        self._add_column(connection, "inventory_items", "cost_per_unit", "TEXT NOT NULL DEFAULT '0.00'")

    def _add_column(self, connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _seed(self, connection: sqlite3.Connection) -> None:
        now = utc_now_iso()
        connection.execute(
            "INSERT INTO companies (name, legal_name, created_at) VALUES (?, ?, ?)",
            ("ServeNova Hospitality Group", "ServeNova Hospitality Group LLC", now),
        )
        restaurant_count = connection.execute("SELECT COUNT(*) AS count FROM restaurants").fetchone()["count"]
        if restaurant_count == 0:
            connection.execute(
                "INSERT INTO restaurants (company_id, name, timezone, currency) VALUES (1, ?, ?, ?)",
                ("ServeNova Bistro", "America/New_York", "USD"),
            )
        else:
            connection.execute("UPDATE restaurants SET company_id = 1 WHERE company_id IS NULL")
        connection.execute(
            """
            INSERT INTO branches (company_id, restaurant_id, name, code, address, timezone, active)
            VALUES (1, 1, ?, ?, ?, ?, 1)
            """,
            ("Downtown", "DT", "100 Market Street", "America/New_York"),
        )
        connection.execute(
            """
            INSERT INTO branches (company_id, restaurant_id, name, code, address, timezone, active)
            VALUES (1, 1, ?, ?, ?, ?, 1)
            """,
            ("Riverside", "RV", "22 Riverwalk Avenue", "America/New_York"),
        )
        for table in ("dining_tables", "menu_items", "orders", "reservations", "inventory_items"):
            connection.execute(f"UPDATE {table} SET branch_id = 1 WHERE branch_id IS NULL")
        users = (
            (1, None, "Olivia Owner", "owner@servenova.local", "owner", SEED_TOKENS["owner"], now),
            (1, 1, "Camila Captain", "captain@servenova.local", "captain", SEED_TOKENS["captain"], now),
            (1, 1, "Cash Morgan", "cashier@servenova.local", "cashier", SEED_TOKENS["cashier"], now),
            (1, 1, "Kai Kitchen", "kitchen@servenova.local", "kitchen_staff", SEED_TOKENS["kitchen_staff"], now),
        )
        connection.executemany(
            """
            INSERT INTO users (company_id, branch_id, name, email, role, api_token, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            users,
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO vendors (company_id, branch_id, name, contact_name, phone, email)
            VALUES (1, ?, ?, ?, ?, ?)
            """,
            (
                (1, "FreshFields Produce", "Nora Supply", "+1555010101", "orders@freshfields.local"),
                (1, "Harbor Seafood", "Sam Harbor", "+1555010102", "sales@harbor.local"),
                (2, "FreshFields Produce", "Nora Supply", "+1555010101", "orders@freshfields.local"),
            ),
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO customers (company_id, branch_id, name, phone, email, loyalty_points, total_spend, visits, created_at, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (1, "Avery Stone", "+1555000001", "avery@example.local", 42, "210.00", 4, now, now),
                (1, "Morgan Lee", "+1555000002", "morgan@example.local", 10, "80.00", 2, now, now),
            ),
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO app_settings (company_id, branch_id, key, value, updated_at)
            VALUES (1, ?, ?, ?, ?)
            """,
            (
                (None, "loyalty.points_per_currency", "1", now),
                (None, "tax.gst_rate", "0.0825", now),
                (1, "receipt.footer", "Thank you for dining with ServeNova", now),
            ),
        )
        if connection.execute("SELECT COUNT(*) AS count FROM dining_tables WHERE branch_id = 1").fetchone()["count"] == 0:
            self._seed_branch(connection, branch_id=1, tables=("Patio 1", "Window 2", "Chef's 3"), statuses=("available", "seated", "reserved"))
        if connection.execute("SELECT COUNT(*) AS count FROM dining_tables WHERE branch_id = 2").fetchone()["count"] == 0:
            self._seed_branch(connection, branch_id=2, tables=("River 1", "Bar 2", "Garden 3"), statuses=("available", "available", "cleaning"))
        if connection.execute("SELECT COUNT(*) AS count FROM orders WHERE branch_id = 1").fetchone()["count"] == 0:
            self._create_seed_order(connection, branch_id=1, table_id=2, created_by=2)

    def _seed_branch(self, connection: sqlite3.Connection, branch_id: int, tables: tuple[str, ...], statuses: tuple[str, ...]) -> None:
        for name, capacity, status in zip(tables, (4, 2, 6), statuses, strict=True):
            connection.execute(
                "INSERT INTO dining_tables (restaurant_id, branch_id, name, capacity, status) VALUES (1, ?, ?, ?, ?)",
                (branch_id, name, capacity, status),
            )
        for name, category, price in (
            ("Citrus Burrata", "Starters", "13.00"),
            ("Smoked Tomato Bisque", "Starters", "9.50"),
            ("Herb Roasted Salmon", "Entrees", "27.00"),
            ("Wild Mushroom Risotto", "Entrees", "22.00"),
            ("Chocolate Olive Oil Cake", "Desserts", "10.00"),
        ):
            connection.execute(
                "INSERT INTO menu_items (restaurant_id, branch_id, name, category, price, available) VALUES (1, ?, ?, ?, ?, 1)",
                (branch_id, name, category, price),
            )
        for name, unit, quantity, par_level, cost_per_unit in (
            ("Salmon filet", "lb", 18 if branch_id == 1 else 8, 12, "8.00"),
            ("Arborio rice", "lb", 7, 10, "2.20"),
            ("Burrata", "each", 9 if branch_id == 1 else 5, 8, "4.50"),
        ):
            connection.execute(
                "INSERT INTO inventory_items (restaurant_id, branch_id, name, unit, quantity, par_level, cost_per_unit) VALUES (1, ?, ?, ?, ?, ?, ?)",
                (branch_id, name, unit, quantity, par_level, cost_per_unit),
            )
        inventory_by_name = {
            row["name"]: row["id"]
            for row in connection.execute("SELECT id, name FROM inventory_items WHERE branch_id = ?", (branch_id,)).fetchall()
        }
        menu_by_name = {
            row["name"]: row["id"]
            for row in connection.execute("SELECT id, name FROM menu_items WHERE branch_id = ?", (branch_id,)).fetchall()
        }
        recipe_rows = (
            (menu_by_name["Citrus Burrata"], inventory_by_name["Burrata"], 1),
            (menu_by_name["Herb Roasted Salmon"], inventory_by_name["Salmon filet"], 1),
            (menu_by_name["Wild Mushroom Risotto"], inventory_by_name["Arborio rice"], 1),
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO menu_item_ingredients (menu_item_id, inventory_item_id, quantity_required)
            VALUES (?, ?, ?)
            """,
            recipe_rows,
        )
        connection.execute(
            """
            INSERT INTO reservations (restaurant_id, branch_id, table_id, guest_name, party_size, starts_at, status)
            VALUES (1, ?, ?, ?, ?, ?, ?)
            """,
            (branch_id, 3 if branch_id == 1 else 6, "Morgan Lee" if branch_id == 1 else "Priya Shah", 5 if branch_id == 1 else 3, "2026-05-05T19:00:00+00:00", "booked"),
        )

    def _create_seed_order(self, connection: sqlite3.Connection, branch_id: int, table_id: int, created_by: int) -> None:
        now = utc_now_iso()
        connection.execute(
            """
            INSERT INTO orders (restaurant_id, branch_id, table_id, guest_name, status, subtotal, tax, total, cgst, sgst, kot_status, created_at, updated_at, created_by)
            VALUES (1, ?, ?, ?, 'preparing', ?, ?, ?, ?, ?, 'preparing', ?, ?, ?)
            """,
            (branch_id, table_id, "Avery Stone", "40.00", "3.30", "43.30", "1.65", "1.65", now, now, created_by),
        )
        order_id = connection.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        for menu_item_id, item_name, quantity, unit_price in (
            (1, "Citrus Burrata", 1, "13.00"),
            (3, "Herb Roasted Salmon", 1, "27.00"),
        ):
            line_total = money(float(unit_price) * quantity)
            connection.execute(
                """
                INSERT INTO order_items (order_id, menu_item_id, item_name, quantity, unit_price, line_total)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (order_id, menu_item_id, item_name, quantity, unit_price, line_total),
            )
