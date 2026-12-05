"""
Rule R6: one row per ticker in a bundle, and item quantities of at least 1.

Rows RAT x10 and RAT x5 need 15 RAT per set. Kept apart, each row was
checked against the same 10 RAT in storage and the bundle reported a
complete set it could not make.
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Bundle, BundleStockMode, User

from .conftest import FakeFIOState, add_bundle, fio_storage, get_csrf_token, log_in_as, make_user, post_form

DUPLICATE_ROWS = {
    "item_ticker_0": "RAT",
    "item_qty_0": "10",
    "item_ticker_1": "DW",
    "item_qty_1": "2",
    "item_ticker_2": "rat",
    "item_qty_2": "5",
}


def bundle_form(**overrides: str) -> dict[str, str]:
    return {"name": "Starter pack", "stock_mode": "fio_sync", "storage_id": "base-1", "storage_name": "Montem"} | overrides


def stored_items(db: Session, bundle_id: int) -> list[tuple[str, int]]:
    db.expire_all()
    return sorted((item.material_ticker, item.quantity) for item in db.get(Bundle, bundle_id).items)


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice")
    log_in_as(client, user)
    return user


def test_form_create_merges_duplicate_tickers(client: TestClient, db: Session, alice: User) -> None:
    assert post_form(client, "/bundles/new", bundle_form(**DUPLICATE_ROWS)).status_code == 303

    bundle = db.query(Bundle).one()
    assert stored_items(db, bundle.id) == [("DW", 2), ("RAT", 15)]


def test_form_edit_merges_duplicate_tickers(client: TestClient, db: Session, alice: User) -> None:
    bundle = add_bundle(db, alice)

    assert post_form(client, f"/bundles/{bundle.id}/edit", bundle_form(**DUPLICATE_ROWS)).status_code == 303

    assert stored_items(db, bundle.id) == [("DW", 2), ("RAT", 15)]


def test_import_merges_duplicate_tickers(client: TestClient, db: Session, alice: User) -> None:
    payload = {"type": "prunderground-bundles", "version": "1.0", "bundles": [{
        "name": "Starter pack",
        "items": [
            {"material_ticker": "RAT", "quantity": 10},
            {"material_ticker": "rat", "quantity": 5},
        ],
    }]}

    client.post(
        "/data/import",
        data={"mode": "merge_update", "csrf_token": get_csrf_token(client)},
        files={"file": ("import.json", json.dumps(payload).encode(), "application/json")},
    )

    bundle = db.query(Bundle).one()
    assert stored_items(db, bundle.id) == [("RAT", 15)]


def test_merged_bundle_reports_no_complete_set(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", 10, "INVENTORY"), ("DW", 50, "INVENTORY")])]
    post_form(client, "/bundles/new", bundle_form(**DUPLICATE_ROWS))

    client.get("/api/dashboard/inventory")

    db.expire_all()
    assert db.query(Bundle).one().available_quantity == 0


def test_sync_counts_duplicate_rows_saved_before_merging(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", 10, "INVENTORY")])]
    bundle = add_bundle(
        db, alice, items=[("RAT", 10), ("RAT", 5)], stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1"
    )

    client.get("/api/dashboard/inventory")

    db.expire_all()
    assert db.get(Bundle, bundle.id).available_quantity == 0


def test_inventory_preview_merges_duplicate_rows(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", 10, "INVENTORY")])]
    items = json.dumps([{"ticker": "RAT", "qty": 10}, {"ticker": "RAT", "qty": 5}])

    response = client.get(f"/bundles/api/inventory-preview?storage_id=base-1&items={items}")

    assert "Can make 0 bundles" in response.text
    assert response.text.count('<td class="ticker">RAT</td>') == 1


@pytest.mark.parametrize("quantity", ["0", "-1", "two"])
def test_form_create_rejects_item_quantity_below_one(
    client: TestClient, db: Session, alice: User, quantity: str
) -> None:
    form = bundle_form(item_ticker_0="RAT", item_qty_0=quantity)

    response = post_form(client, "/bundles/new", form)

    assert response.status_code == 400
    assert "items" in response.json()["detail"]
    assert db.query(Bundle).count() == 0


@pytest.mark.parametrize("quantity", ["0", "-1", "two"])
def test_form_edit_rejects_item_quantity_below_one(
    client: TestClient, db: Session, alice: User, quantity: str
) -> None:
    bundle = add_bundle(db, alice, items=[("RAT", 3)])
    form = bundle_form(item_ticker_0="RAT", item_qty_0=quantity)

    response = post_form(client, f"/bundles/{bundle.id}/edit", form)

    assert response.status_code == 400
    assert stored_items(db, bundle.id) == [("RAT", 3)]


def test_blank_item_quantity_means_one(client: TestClient, db: Session, alice: User) -> None:
    post_form(client, "/bundles/new", bundle_form(item_ticker_0="RAT", item_qty_0=""))

    bundle = db.query(Bundle).one()
    assert stored_items(db, bundle.id) == [("RAT", 1)]
