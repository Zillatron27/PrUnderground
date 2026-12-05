#!/usr/bin/env python3
"""
Migration script for v1.2.0: add stock_synced_at to listings and bundles.

Adds a nullable DATETIME column 'stock_synced_at' to the listings and bundles
tables if it doesn't already exist. It records when each item's FIO figure
(available_quantity) was last actually refreshed, so the browse page can show
a stale figure as stale even when the owner's sync itself succeeded.

Backfill: rows that already hold an available_quantity get stock_synced_at
from their owner's users.fio_last_synced. Before this column existed, that
was the only record of when FIO data was fetched, and it is the most recent
moment the figure could have been refreshed, so it is the best available
estimate. It can be too recent (the item's storage may have been missing
from that sync), never too old, and the next sync that sees the storage
replaces it with the true time. Rows without an available_quantity have no
FIO figure to date and stay NULL. Only NULL values are filled, so a second
run changes nothing.

Safe to run more than once.

Usage:
    python scripts/add_stock_synced_at.py
"""

import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text

from app.database import engine

TABLES = ("listings", "bundles")


def check_column_exists(table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table."""
    inspector = inspect(engine)
    columns = [col["name"] for col in inspector.get_columns(table_name)]
    return column_name in columns


def add_column(table_name: str) -> None:
    """Add the stock_synced_at column to one table if it doesn't exist."""
    if check_column_exists(table_name, "stock_synced_at"):
        print(f"Column 'stock_synced_at' already exists in {table_name} table.")
        return

    print(f"Adding 'stock_synced_at' column to {table_name} table...")
    with engine.connect() as conn:
        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN stock_synced_at DATETIME"))
        conn.commit()
    print(f"Column 'stock_synced_at' added to {table_name}.")


def backfill(table_name: str) -> None:
    """Date existing FIO figures with their owner's last sync time (see module docstring)."""
    with engine.connect() as conn:
        result = conn.execute(
            text(
                f"UPDATE {table_name} SET stock_synced_at = "
                f"(SELECT users.fio_last_synced FROM users WHERE users.id = {table_name}.user_id) "
                f"WHERE stock_synced_at IS NULL AND available_quantity IS NOT NULL "
                f"AND user_id IN (SELECT id FROM users WHERE fio_last_synced IS NOT NULL)"
            )
        )
        conn.commit()
    print(f"Backfilled stock_synced_at on {result.rowcount} {table_name} row(s).")


def main() -> None:
    for table_name in TABLES:
        add_column(table_name)
        backfill(table_name)


if __name__ == "__main__":
    main()
