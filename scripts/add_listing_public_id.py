#!/usr/bin/env python3
"""
Migration script for v1.3.0: add public_id to listings.

Adds the column, gives every listing without one a random ID, and creates the
unique index. Safe to run more than once: a second run fills in only listings
created by the old version in between, and changes no existing ID.

Runs before the upgrade, against the old version's code, so it generates the
IDs itself (as app.models.new_public_id does) instead of importing that.

Usage:
    python scripts/add_listing_public_id.py
"""

import os
import secrets
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text

from app.database import engine


def main() -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("listings")}
    with engine.begin() as conn:
        if "public_id" in columns:
            print("Column 'public_id' already exists in listings table.")
        else:
            conn.execute(text("ALTER TABLE listings ADD COLUMN public_id VARCHAR(16)"))
            print("Column 'public_id' added to listings.")

        ids = conn.execute(text("SELECT id FROM listings WHERE public_id IS NULL")).scalars().all()
        for listing_id in ids:
            conn.execute(
                text("UPDATE listings SET public_id = :public_id WHERE id = :id"),
                {"public_id": secrets.token_hex(8), "id": listing_id},
            )
        print(f"Gave a public_id to {len(ids)} listing(s).")

        # The name SQLAlchemy gives the index in a new database.
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_listings_public_id ON listings (public_id)"))


if __name__ == "__main__":
    main()
