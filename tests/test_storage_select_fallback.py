"""
Rule R3: a failed FIO lookup must not unlink a listing or bundle.

The edit forms save whichever storage option is selected. When FIO cannot
supply the storage list, the linked storage is still offered, selected, from
the id and name stored on the item, so saving keeps the link.
"""

import re
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.fio_client import FIOError
from app.models import Bundle, BundleStockMode, Listing, User

from .conftest import FakeFIOState, add_bundle, add_listing, fio_storage, log_in_as, make_user, post_form

SELECTED_OPTION = re.compile(r'<option value="([^"]*)"\s+data-name="([^"]*)"\s+selected>')


def selected_option(html: str) -> Optional[tuple[str, str]]:
    """(value, data-name) of the selected option, as the form's script reads them."""
    match = SELECTED_OPTION.search(html)
    return (match.group(1), match.group(2)) if match else None


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice")
    log_in_as(client, user)
    return user


@pytest.mark.parametrize("url", ["/listings/api/storages", "/bundles/api/storages"])
def test_linked_storage_stays_selected_when_fio_fails(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState, url: str
) -> None:
    add_listing(db, alice, storage_id="base-1", storage_name="Montem")
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get(f"{url}?selected=base-1")

    assert selected_option(response.text) == ("base-1", "Montem")
    assert "FIO could not be reached" in response.text


def test_bundle_storage_name_is_used_when_only_a_bundle_holds_it(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    add_bundle(db, alice, stock_mode=BundleStockMode.FIO_SYNC, storage_id="wh-9", storage_name="Moria Station")
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get("/bundles/api/storages?selected=wh-9")

    assert selected_option(response.text) == ("wh-9", "Moria Station")


def test_linked_storage_missing_from_fio_list_stays_selected(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    add_listing(db, alice, storage_id="base-1", storage_name="Montem")
    fake_fio.storages["alice"] = [fio_storage("base-2", [], name="Katoa")]

    response = client.get("/listings/api/storages?selected=base-1")

    assert selected_option(response.text) == ("base-1", "Montem")
    assert 'value="base-2"' in response.text


def test_saving_listing_form_after_fio_failure_keeps_the_link(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    listing = add_listing(db, alice, storage_id="base-1", storage_name="Montem", available_quantity=12)
    fake_fio.data_error = FIOError("FIO API error: 503")
    option = selected_option(client.get("/listings/api/storages?selected=base-1").text)
    assert option is not None
    storage_id, storage_name = option

    response = post_form(client, f"/listings/{listing.id}/edit", {
        "material_ticker": "RAT",
        "price_type": "contact_me",
        "listing_type": "standing",
        "storage_id": storage_id,
        "storage_name": storage_name,
    })

    assert response.status_code == 303
    db.expire_all()
    saved = db.get(Listing, listing.id)
    assert saved.storage_id == "base-1"
    assert saved.storage_name == "Montem"
    assert saved.available_quantity == 12


def test_saving_bundle_form_after_fio_failure_keeps_the_link(
    client: TestClient, db: Session, alice: User, fake_fio: FakeFIOState
) -> None:
    bundle = add_bundle(
        db, alice, stock_mode=BundleStockMode.FIO_SYNC, storage_id="base-1",
        storage_name="Montem", available_quantity=2,
    )
    fake_fio.data_error = FIOError("FIO API error: 503")
    option = selected_option(client.get("/bundles/api/storages?selected=base-1").text)
    assert option is not None
    storage_id, storage_name = option

    response = post_form(client, f"/bundles/{bundle.id}/edit", {
        "name": "Starter pack",
        "stock_mode": "fio_sync",
        "storage_id": storage_id,
        "storage_name": storage_name,
        "item_ticker_0": "RAT",
        "item_qty_0": "1",
    })

    assert response.status_code == 303
    db.expire_all()
    saved = db.get(Bundle, bundle.id)
    assert saved.storage_id == "base-1"
    assert saved.storage_name == "Montem"
    assert saved.available_quantity == 2


def test_no_saved_option_without_a_link(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get("/listings/api/storages")

    assert selected_option(response.text) is None
    assert "FIO could not be reached" in response.text
