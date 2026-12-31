"""
The Contract button and its dialog. app.js builds the contract text from the
form's data attributes and fields, which is what these tests check.
"""

import re
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Exchange, Planet, PriceType, User

from .conftest import add_listing, make_user, table_body


@pytest.fixture
def seller(db: Session) -> User:
    user = make_user(db, "seller")
    user.company_code = "SELL"
    db.commit()
    return user


def dialog(client: TestClient, db: Session, seller: User, **fields: Any) -> str:
    listing = add_listing(db, seller, **fields)
    response = client.get(f"/listings/{listing.public_id}/contract")
    assert response.status_code == 200
    return response.text


def attributes(html: str) -> dict[str, str]:
    form = re.search(r'<form id="contract-form"([^>]*)>', html)
    assert form
    return dict(re.findall(r'data-(\w+)="([^"]*)"', form.group(1)))


def price_field(html: str) -> str | None:
    field = re.search(r'<input type="number" id="contract-price"[^>]*>', html)
    assert field
    value = re.search(r' value="([^"]*)"', field.group(0))
    return value.group(1) if value else None


def test_both_listing_tables_offer_it(client: TestClient, db: Session, seller: User) -> None:
    listing = add_listing(db, seller)

    for page in ("/listings/", "/u/seller"):
        html = client.get(page).text
        assert f'hx-get="/listings/{listing.public_id}/contract"' in table_body(html), page
        assert 'id="modal-container"' in html, page


def test_cx_relative_listing_fills_in_everything(client: TestClient, db: Session, seller: User) -> None:
    db.add(Exchange(material_ticker="DW", exchange_code="NC1", price_ask=98.7))

    html = dialog(
        client, db, seller, material_ticker="DW", quantity=42, location="Moria Station",
        price_type=PriceType.CX_RELATIVE, price_value=-12.5, price_exchange="NC1",
    )

    assert attributes(html) == {
        "ticker": "DW", "location": "Moria Station", "currency": "NCC", "available": "42",
    }
    assert price_field(html) == "86.36"
    assert "SELL" in html


@pytest.mark.parametrize(("value", "shown"), [(149.99, "149.99"), (150, "150"), (1000.5, "1000.50")])
def test_fixed_price_is_exact_and_leaves_the_currency_to_the_game(
    client: TestClient, db: Session, seller: User, value: float, shown: str
) -> None:
    html = dialog(client, db, seller, price_type=PriceType.ABSOLUTE, price_value=value)

    assert price_field(html) == shown
    assert "currency" not in attributes(html)


def test_listing_without_a_price_asks_for_one(client: TestClient, db: Session, seller: User) -> None:
    html = dialog(client, db, seller, price_type=PriceType.CONTACT_ME)

    assert price_field(html) is None
    assert "Agree a price with the seller" in html


def test_a_code_becomes_the_name_the_game_can_search_for(client: TestClient, db: Session, seller: User) -> None:
    db.add(Planet(planet_id="AB-123c", natural_id="AB-123c", name="Griffonstone", is_station=0))
    db.commit()

    assert attributes(dialog(client, db, seller, location="NC1"))["location"] == "Moria Station"
    assert attributes(dialog(client, db, seller, location="AB-123c"))["location"] == "Griffonstone"


def test_free_text_location_is_shown_but_not_put_in_the_contract(
    client: TestClient, db: Session, seller: User
) -> None:
    html = dialog(client, db, seller, location="Ask <me>")

    assert "location" not in attributes(html)
    assert "Ask &lt;me&gt; (choose it in the draft)" in html


def test_expired_unknown_and_database_ids_are_not_found(client: TestClient, db: Session, seller: User) -> None:
    current = add_listing(db, seller)
    expired = add_listing(db, seller, expires_at=datetime.now() - timedelta(days=3))

    for listing_id in (expired.public_id, "0" * 16, current.id):
        assert client.get(f"/listings/{listing_id}/contract").status_code == 404


def test_the_seller_is_copied_by_user_name_as_the_recipient_field_asks(
    client: TestClient, db: Session, seller: User
) -> None:
    html = dialog(client, db, seller)
    assert 'data-copy="seller"' in html
    assert "seller (SELL)" in html

    seller.managing_director = "In-game Name"
    db.commit()
    assert 'data-copy="In-game Name"' in dialog(client, db, seller)
