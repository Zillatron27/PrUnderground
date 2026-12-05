"""
Rule R4: keep the last known FIO figure, but show its real age per item.

A sync that succeeds while an item's storage is missing from FIO's answer
keeps the item's available_quantity and leaves its stock_synced_at alone.
"""

import importlib.util
from datetime import datetime, timedelta
from types import ModuleType

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clock import utc_now
from app.models import Bundle, BundleStockMode, Listing, User

from .conftest import REPO_ROOT, FakeFIOState, add_bundle, add_listing, fio_storage, log_in_as, make_user

LONG_AGO = datetime(2026, 1, 1, 12, 0, 0)
STALE_TITLE = "FIO stock not refreshed in over a day"


def sync_dashboard(client: TestClient) -> None:
    """Load the dashboard inventory fragment, which runs the owner's FIO sync."""
    response = client.get("/api/dashboard/inventory")
    assert response.status_code == 200


@pytest.mark.parametrize("fio_storages", [[fio_storage("other-base", [("RAT", 99, "INVENTORY")])], []],
                         ids=["storage-absent", "fio-returned-nothing"])
def test_sync_keeps_figure_and_its_age_when_storage_is_absent(
    client: TestClient, db: Session, fake_fio: FakeFIOState, fio_storages: list
) -> None:
    user = make_user(db, "alice")
    fake_fio.storages["alice"] = fio_storages
    listing = add_listing(
        db, user, storage_id="base-1", available_quantity=42, stock_synced_at=LONG_AGO
    )
    bundle = add_bundle(
        db, user, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1",
        available_quantity=3, stock_synced_at=LONG_AGO,
    )
    log_in_as(client, user)

    sync_dashboard(client)

    db.expire_all()
    assert db.get(User, user.id).fio_last_synced is not None
    stored_listing = db.get(Listing, listing.id)
    assert stored_listing.available_quantity == 42
    assert stored_listing.stock_synced_at == LONG_AGO
    stored_bundle = db.get(Bundle, bundle.id)
    assert stored_bundle.available_quantity == 3
    assert stored_bundle.stock_synced_at == LONG_AGO


def test_sync_advances_age_when_storage_is_present(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    user = make_user(db, "alice")
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", 30, "INVENTORY")])]
    listing = add_listing(db, user, storage_id="base-1", available_quantity=42, stock_synced_at=LONG_AGO)
    bundle = add_bundle(
        db, user, items=[("RAT", 10)], stock_mode=BundleStockMode.FIO_SYNC,
        storage_id="base-1", available_quantity=0, stock_synced_at=LONG_AGO,
    )
    log_in_as(client, user)
    before = utc_now()

    sync_dashboard(client)

    db.expire_all()
    stored_listing = db.get(Listing, listing.id)
    assert stored_listing.available_quantity == 30
    assert stored_listing.stock_synced_at >= before
    stored_bundle = db.get(Bundle, bundle.id)
    assert stored_bundle.available_quantity == 3
    assert stored_bundle.stock_synced_at >= before


def test_browse_marks_figure_stale_by_item_not_by_owner(client: TestClient, db: Session) -> None:
    # The owner synced a minute ago, but this item's figure is from long ago.
    user = make_user(db, "alice")
    user.fio_last_synced = utc_now() - timedelta(minutes=1)
    db.commit()
    add_listing(db, user, storage_id="base-1", available_quantity=42, stock_synced_at=LONG_AGO)

    assert STALE_TITLE in client.get("/listings/").text


def test_browse_does_not_mark_fresh_figure_stale(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(
        db, user, storage_id="base-1", available_quantity=42,
        stock_synced_at=utc_now() - timedelta(hours=1),
    )

    assert STALE_TITLE not in client.get("/listings/").text


def test_browse_never_marks_manual_listing_stale(client: TestClient, db: Session) -> None:
    add_listing(db, make_user(db, "alice"), quantity=5)

    assert STALE_TITLE not in client.get("/listings/").text


def load_migration() -> ModuleType:
    path = REPO_ROOT / "scripts" / "add_stock_synced_at.py"
    spec = importlib.util.spec_from_file_location("add_stock_synced_at", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_backfills_from_owner_sync_and_is_idempotent(db: Session) -> None:
    synced = datetime(2026, 11, 30, 8, 0, 0)
    user = make_user(db, "alice")
    user.fio_last_synced = synced
    never_synced_owner = make_user(db, "bob")
    db.commit()
    with_figure = add_listing(db, user, storage_id="base-1", available_quantity=7)
    without_figure = add_listing(db, user, quantity=7)
    owner_never_synced = add_listing(db, never_synced_owner, storage_id="b", available_quantity=1)
    bundle = add_bundle(db, user, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1", available_quantity=2)
    migration = load_migration()

    migration.main()
    migration.main()

    db.expire_all()
    assert db.get(Listing, with_figure.id).stock_synced_at == synced
    assert db.get(Listing, without_figure.id).stock_synced_at is None
    assert db.get(Listing, owner_never_synced.id).stock_synced_at is None
    assert db.get(Bundle, bundle.id).stock_synced_at == synced
