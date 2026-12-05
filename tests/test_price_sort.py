"""
Sorting listings by price compares the prices buyers see.

A CX-relative listing stores an offset ("CX +10%"), not a price, so it is
sorted by the price calculated from the cached CX ask, the same figure the
price column shows. Without a CX price it sorts after priced listings, and
"contact me" listings come last.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Exchange, PriceType

from .conftest import add_listing, listing_order, make_user

TICKERS = ["AAA", "RAT", "H2O", "DW", "FE", "CU"]


@pytest.fixture
def priced_listings(db: Session) -> None:
    user = make_user(db, "alice")
    db.add_all([
        Exchange(material_ticker="RAT", exchange_code="NC1", price_ask=100.0),
        Exchange(material_ticker="DW", exchange_code="NC1", price_ask=20.0),
    ])
    db.commit()
    add_listing(db, user, material_ticker="AAA", price_type=PriceType.ABSOLUTE, price_value=50.0)
    # CX +10% of 100 = 110
    add_listing(db, user, material_ticker="RAT", price_type=PriceType.CX_RELATIVE,
                price_value=10.0, price_exchange="NC1", price_cx_is_absolute=False)
    add_listing(db, user, material_ticker="H2O", price_type=PriceType.ABSOLUTE, price_value=300.0)
    # CX + 500 on an ask of 20 = 520
    add_listing(db, user, material_ticker="DW", price_type=PriceType.CX_RELATIVE,
                price_value=500.0, price_exchange="NC1", price_cx_is_absolute=True)
    # No CX price known for FE, so no price to compare.
    add_listing(db, user, material_ticker="FE", price_type=PriceType.CX_RELATIVE,
                price_value=-5.0, price_exchange="NC1")
    add_listing(db, user, material_ticker="CU", price_type=PriceType.CONTACT_ME)


def test_price_ascending_uses_calculated_cx_prices(client: TestClient, priced_listings: None) -> None:
    order = listing_order(client.get("/listings/?sort=price:asc").text, TICKERS)

    assert order == ["AAA", "RAT", "H2O", "DW", "FE", "CU"]


def test_price_descending_keeps_unpriced_listings_last(client: TestClient, priced_listings: None) -> None:
    order = listing_order(client.get("/listings/?sort=price:desc").text, TICKERS)

    assert order == ["DW", "H2O", "RAT", "AAA", "FE", "CU"]


def test_repeated_price_sort_does_not_break_the_query(client: TestClient, priced_listings: None) -> None:
    response = client.get("/listings/?sort=price:asc,price:desc")

    assert response.status_code == 200
