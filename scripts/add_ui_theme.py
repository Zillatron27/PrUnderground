#!/usr/bin/env python3
"""
Migration script: add ui_theme column to users table.

Adds 'ui_theme' (VARCHAR(20), nullable) if it doesn't already exist. NULL
means the user has not chosen a UI theme, which renders as the default.
Safe to run more than once.

Usage:
    python scripts/add_ui_theme.py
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
    """Add the ui_theme column to the users table if it doesn't exist."""
    if check_column_exists("users", "ui_theme"):
        print("Column 'ui_theme' already exists in users table.")
        return

    print("Adding 'ui_theme' column to users table...")
    with engine.connect() as conn:
        conn.execute(text("ALTER TABLE users ADD COLUMN ui_theme VARCHAR(20)"))
        conn.commit()
    print("Column 'ui_theme' added successfully!")


if __name__ == "__main__":
    main()
