"""Prices are shown as they are, because contracts are made from them."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Exchange, PriceType
from app.utils import format_amount

from .conftest import add_bundle, add_listing, make_user, table_body


@pytest.mark.parametrize(
    ("value", "text"),
    [(150, "150"), (149.99, "149.99"), (0.5, "0.5"), (1500.4, "1,500.4"), (1000, "1,000"), (0, "0"), (86.3625, "86.36")],
)
def test_format_amount(value: float, text: str) -> None:
    assert format_amount(value) == text


def test_signed_amounts() -> None:
    assert (format_amount(10, signed=True), format_amount(-2.5, signed=True)) == ("+10", "-2.5")


def test_listing_price_keeps_its_decimals_in_every_layout_and_when_copied(client: TestClient, db: Session) -> None:
    add_listing(db, make_user(db, "alice"), price_type=PriceType.ABSOLUTE, price_value=149.99)

    body = table_body(client.get("/listings/").text)

    assert body.count("149.99/u<") == 2  # wide and narrow
    assert 'data-copy="149.99"' in body
    assert "150" not in body


def test_calculated_price_and_offset_keep_their_decimals(client: TestClient, db: Session) -> None:
    db.add(Exchange(material_ticker="RAT", exchange_code="NC1", price_ask=98.7))
    add_listing(db, make_user(db, "alice"), price_type=PriceType.CX_RELATIVE, price_value=-12.5, price_exchange="NC1")

    body = table_body(client.get("/listings/").text)

    assert "CX.NC1-12.5%" in body
    assert "(86.36/u)" in body
    assert 'data-copy="86.36"' in body


def test_bundle_price_keeps_its_decimals(client: TestClient, db: Session) -> None:
    add_bundle(db, make_user(db, "alice"), price=1999.5, currency="AIC")

    body = table_body(client.get("/bundles/").text)

    assert "1,999.5 AIC" in body
    assert 'data-copy="1999.50"' in body
