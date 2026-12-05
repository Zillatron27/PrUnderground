"""
Rule R5: only StorageItems of Type INVENTORY count as stock.

FIO also lists BLOCKED (reserved space) and SHIPMENT (in-transit packages)
entries in a storage; neither is sellable stock.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.fio_client import extract_storage_locations
from app.models import Bundle, BundleStockMode, Listing

from .conftest import FakeFIOState, add_bundle, add_listing, fio_storage, log_in_as, make_user

MIXED_ITEMS = [
    ("RAT", 10, "INVENTORY"),
    ("RAT", 5, "BLOCKED"),
    ("RAT", 7, "SHIPMENT"),
    ("DW", 4, "SHIPMENT"),
]


def test_extract_counts_only_inventory_items() -> None:
    [location] = extract_storage_locations([fio_storage("base-1", MIXED_ITEMS)], sites=[])

    assert location["items"] == {"RAT": 10}


def test_sync_counts_only_inventory_for_listings_and_bundles(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    user = make_user(db, "alice")
    fake_fio.storages["alice"] = [fio_storage("base-1", MIXED_ITEMS)]
    rat = add_listing(db, user, material_ticker="RAT", storage_id="base-1", storage_name="Base")
    water = add_listing(db, user, material_ticker="DW", storage_id="base-1", storage_name="Base")
    bundle = add_bundle(
        db, user, items=[("RAT", 5)], stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1"
    )
    log_in_as(client, user)

    client.get("/api/dashboard/inventory")

    db.expire_all()
    assert db.get(Listing, rat.id).available_quantity == 10
    assert db.get(Listing, water.id).available_quantity == 0
    assert db.get(Bundle, bundle.id).available_quantity == 2
