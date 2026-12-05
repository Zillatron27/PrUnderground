"""
Rule R2: changing what an item is synced against forgets its FIO figure.

When a listing's or bundle's storage changes or is cleared, or a listing's
material changes, the stored available_quantity (and its stock_synced_at) is
cleared in the same save, so a frozen FIO figure is never shown for something
no longer synced.
"""

import json
from datetime import datetime
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Bundle, BundleStockMode, Listing, User

from .conftest import add_bundle, add_listing, get_csrf_token, log_in_as, make_user, post_form

SYNCED = datetime(2026, 12, 1, 9, 0, 0)


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice")
    log_in_as(client, user)
    return user


def linked_listing(db: Session, user: User) -> Listing:
    return add_listing(
        db, user, material_ticker="RAT", storage_id="base-1", storage_name="Montem",
        available_quantity=40, stock_synced_at=SYNCED,
    )


def listing_form(ticker: str = "RAT", storage_id: str = "base-1", storage_name: str = "Montem") -> dict[str, str]:
    return {
        "material_ticker": ticker,
        "price_type": "contact_me",
        "listing_type": "standing",
        "storage_id": storage_id,
        "storage_name": storage_name,
    }


def saved_listing(db: Session, listing_id: int) -> Listing:
    db.expire_all()
    return db.get(Listing, listing_id)


@pytest.mark.parametrize(
    ("form", "expected_storage"),
    [
        (listing_form(storage_id="base-2", storage_name="Katoa"), "base-2"),
        (listing_form(storage_id="", storage_name=""), None),
        (listing_form(ticker="DW"), "base-1"),
    ],
    ids=["storage-changed", "storage-cleared", "material-changed"],
)
def test_listing_edit_clears_figure(
    client: TestClient, db: Session, alice: User, form: dict[str, str], expected_storage: Optional[str]
) -> None:
    listing = linked_listing(db, alice)

    assert post_form(client, f"/listings/{listing.id}/edit", form).status_code == 303

    saved = saved_listing(db, listing.id)
    assert saved.storage_id == expected_storage
    assert saved.available_quantity is None
    assert saved.stock_synced_at is None


def test_listing_edit_keeps_figure_when_link_unchanged(client: TestClient, db: Session, alice: User) -> None:
    listing = linked_listing(db, alice)

    post_form(client, f"/listings/{listing.id}/edit", listing_form())

    saved = saved_listing(db, listing.id)
    assert saved.available_quantity == 40
    assert saved.stock_synced_at == SYNCED


def test_unlinked_listing_shows_typed_quantity_after_unlinking(
    client: TestClient, db: Session, alice: User
) -> None:
    listing = linked_listing(db, alice)
    form = listing_form(storage_id="", storage_name="") | {"quantity": "3"}

    post_form(client, f"/listings/{listing.id}/edit", form)

    assert saved_listing(db, listing.id).effective_quantity == 3


def bundle_form(stock_mode: str = "fio_sync", storage_id: str = "base-1") -> dict[str, str]:
    return {
        "name": "Starter pack",
        "stock_mode": stock_mode,
        "storage_id": storage_id,
        "storage_name": "Somewhere",
        "item_ticker_0": "RAT",
        "item_qty_0": "1",
    }


@pytest.mark.parametrize(
    "form",
    [bundle_form(storage_id="base-2"), bundle_form(storage_id=""), bundle_form(stock_mode="manual")],
    ids=["storage-changed", "storage-cleared", "left-fio-sync"],
)
def test_bundle_edit_clears_figure(client: TestClient, db: Session, alice: User, form: dict[str, str]) -> None:
    bundle = add_bundle(
        db, alice, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1",
        available_quantity=4, stock_synced_at=SYNCED,
    )

    assert post_form(client, f"/bundles/{bundle.id}/edit", form).status_code == 303

    db.expire_all()
    saved = db.get(Bundle, bundle.id)
    assert saved.available_quantity is None
    assert saved.stock_synced_at is None


def test_bundle_edit_keeps_figure_when_storage_unchanged(client: TestClient, db: Session, alice: User) -> None:
    bundle = add_bundle(
        db, alice, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1",
        available_quantity=4, stock_synced_at=SYNCED,
    )

    post_form(client, f"/bundles/{bundle.id}/edit", bundle_form())

    db.expire_all()
    assert db.get(Bundle, bundle.id).available_quantity == 4


def upload(browser: TestClient, payload: dict) -> None:
    response = browser.post(
        "/data/import",
        data={"mode": "merge_update", "csrf_token": get_csrf_token(browser)},
        files={"file": ("import.json", json.dumps(payload).encode(), "application/json")},
    )
    assert response.status_code == 200, response.text


def test_import_update_clears_listing_figure_when_storage_changes(
    client: TestClient, db: Session, alice: User
) -> None:
    listing = linked_listing(db, alice)

    upload(client, {"type": "prunderground-listings", "version": "1.0",
                    "listings": [{"material_ticker": "RAT", "storage_id": "base-2"}]})

    saved = saved_listing(db, listing.id)
    assert saved.storage_id == "base-2"
    assert saved.available_quantity is None


def test_import_update_clears_bundle_figure_when_storage_changes(
    client: TestClient, db: Session, alice: User
) -> None:
    bundle = add_bundle(db, alice, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1", available_quantity=4)

    upload(client, {"type": "prunderground-bundles", "version": "1.0", "bundles": [
        {"name": "Starter pack", "storage_id": None, "items": [{"material_ticker": "RAT", "quantity": 1}]}
    ]})

    db.expire_all()
    saved = db.get(Bundle, bundle.id)
    assert saved.storage_id is None
    assert saved.available_quantity is None
