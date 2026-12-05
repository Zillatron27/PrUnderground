"""
Rule R8: bad form input is a 400, not a 500, and is never saved.

The listing and bundle forms are checked with the same rules as the JSON
import. Zero stock and blank quantities stay valid: the app allows saves and
shows honest state.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Bundle, Listing, PriceType, User
from app.schemas import VALID_EXCHANGES

from .conftest import add_bundle, add_listing, log_in_as, make_user, post_form

LISTING_FORM = {
    "material_ticker": "RAT",
    "price_type": "absolute",
    "price_value_absolute": "100",
    "price_exchange": "NC1",
    "listing_type": "standing",
    "quantity": "5",
}

BAD_LISTING_INPUT = {
    "unknown-price-type": {"price_type": "free"},
    "unknown-listing-type": {"listing_type": "forever"},
    "negative-quantity": {"quantity": "-1"},
    "negative-reserve": {"reserve_quantity": "-1"},
    "negative-threshold": {"low_stock_threshold": "-1"},
    "negative-absolute-price": {"price_value_absolute": "-5"},
    "unknown-exchange": {"price_exchange": "XX9"},
    "blank-material": {"material_ticker": "  "},
}

BUNDLE_FORM = {
    "name": "Starter pack",
    "stock_mode": "manual",
    "quantity": "5",
    "price": "1000",
    "currency": "NCC",
    "listing_type": "standing",
    "item_ticker_0": "RAT",
    "item_qty_0": "1",
}

BAD_BUNDLE_INPUT = {
    "unknown-stock-mode": {"stock_mode": "sometimes"},
    "unknown-listing-type": {"listing_type": "forever"},
    "unknown-currency": {"currency": "USD"},
    "negative-price": {"price": "-1"},
    "negative-quantity": {"quantity": "-1"},
    "negative-ready-quantity": {"stock_mode": "made_to_order", "ready_quantity": "-1"},
    "negative-threshold": {"low_stock_threshold": "-1"},
    "blank-name": {"name": "   "},
}


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice")
    log_in_as(client, user)
    return user


@pytest.mark.parametrize("bad", BAD_LISTING_INPUT.values(), ids=BAD_LISTING_INPUT.keys())
def test_listing_create_rejects_bad_input(
    client: TestClient, db: Session, alice: User, bad: dict[str, str]
) -> None:
    response = post_form(client, "/listings/new", LISTING_FORM | bad)

    assert response.status_code == 400
    assert db.query(Listing).count() == 0


@pytest.mark.parametrize("bad", BAD_LISTING_INPUT.values(), ids=BAD_LISTING_INPUT.keys())
def test_listing_edit_rejects_bad_input(
    client: TestClient, db: Session, alice: User, bad: dict[str, str]
) -> None:
    listing = add_listing(db, alice, material_ticker="RAT", quantity=7)

    response = post_form(client, f"/listings/{listing.id}/edit", LISTING_FORM | bad)

    assert response.status_code == 400
    db.expire_all()
    assert db.get(Listing, listing.id).quantity == 7


def test_listing_error_names_the_field(client: TestClient, alice: User) -> None:
    response = post_form(client, "/listings/new", LISTING_FORM | {"quantity": "-1"})

    assert "quantity" in response.json()["detail"]


@pytest.mark.parametrize(
    "good",
    [
        {"quantity": "0"},
        {"quantity": ""},
        {"price_type": "cx_relative", "price_value_cx": "-10"},
        {"price_type": "contact_me"},
    ],
    ids=["zero-quantity", "blank-quantity", "negative-cx-offset", "contact-me"],
)
def test_listing_honest_states_still_save(
    client: TestClient, db: Session, alice: User, good: dict[str, str]
) -> None:
    response = post_form(client, "/listings/new", LISTING_FORM | good)

    assert response.status_code == 303
    assert db.query(Listing).count() == 1


def test_listing_form_values_are_normalised(client: TestClient, db: Session, alice: User) -> None:
    form = LISTING_FORM | {"material_ticker": " rat ", "price_exchange": "nc1", "notes": "", "low_stock_threshold": ""}

    post_form(client, "/listings/new", form)

    listing = db.query(Listing).one()
    assert listing.material_ticker == "RAT"
    assert listing.price_exchange == "NC1"
    assert listing.price_type == PriceType.ABSOLUTE
    assert listing.notes is None
    assert listing.low_stock_threshold == 10
    assert listing.reserve_quantity == 0


@pytest.mark.parametrize("bad", BAD_BUNDLE_INPUT.values(), ids=BAD_BUNDLE_INPUT.keys())
def test_bundle_create_rejects_bad_input(
    client: TestClient, db: Session, alice: User, bad: dict[str, str]
) -> None:
    response = post_form(client, "/bundles/new", BUNDLE_FORM | bad)

    assert response.status_code == 400
    assert db.query(Bundle).count() == 0


@pytest.mark.parametrize("bad", BAD_BUNDLE_INPUT.values(), ids=BAD_BUNDLE_INPUT.keys())
def test_bundle_edit_rejects_bad_input(
    client: TestClient, db: Session, alice: User, bad: dict[str, str]
) -> None:
    bundle = add_bundle(db, alice, quantity=7)

    response = post_form(client, f"/bundles/{bundle.id}/edit", BUNDLE_FORM | bad)

    assert response.status_code == 400
    db.expire_all()
    assert db.get(Bundle, bundle.id).quantity == 7


@pytest.mark.parametrize(
    "good",
    [{"quantity": "0"}, {"quantity": ""}, {"contact_me": "on", "price": "", "currency": ""}],
    ids=["zero-quantity", "blank-quantity", "contact-me"],
)
def test_bundle_honest_states_still_save(
    client: TestClient, db: Session, alice: User, good: dict[str, str]
) -> None:
    response = post_form(client, "/bundles/new", BUNDLE_FORM | good)

    assert response.status_code == 303
    assert db.query(Bundle).count() == 1


def test_listing_form_offers_exactly_the_exchanges_validation_accepts(
    client: TestClient, db: Session
) -> None:
    # The dropdown is written out in the template; this keeps it from drifting
    # away from the codes the server will accept.
    owner = make_user(db, "seller")
    log_in_as(client, owner)

    page = client.get("/listings/new").text
    select_start = page.index('id="price_exchange"')
    select_html = page[select_start : page.index("</select>", select_start)]
    offered = set(re.findall(r'<option value="([A-Z0-9]+)"', select_html))

    assert offered == set(VALID_EXCHANGES)


def test_generated_api_docs_are_not_published(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
