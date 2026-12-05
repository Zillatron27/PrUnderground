#!/usr/bin/env python3
"""
Migration script for v1.1.3: add session_version column to users table.

Adds 'session_version' (INTEGER NOT NULL DEFAULT 0) if it doesn't already exist.
Safe to run more than once.

Usage:
    python scripts/add_session_version.py
"""

import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text

from app.database import engine


def check_column_exists(table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table."""
    inspector = inspect(engine)
    columns = [col["name"] for col in inspector.get_columns(table_name)]
    return column_name in columns


def main() -> None:
    """Add the session_version column to the users table if it doesn't exist."""
    if check_column_exists("users", "session_version"):
        print("Column 'session_version' already exists in users table.")
        return

    print("Adding 'session_version' column to users table...")
    with engine.connect() as conn:
        conn.execute(
            text("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0")
        )
        conn.commit()
    print("Column 'session_version' added successfully!")


if __name__ == "__main__":
    main()
