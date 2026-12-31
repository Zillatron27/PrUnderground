"""
The public API, /api/v1. Other people's tools depend on its shape, so
test_response_shape_is_frozen must only ever be changed to add a field.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Exchange, Planet, PriceType, UsageStats, User

from .conftest import add_listing, log_in_as, make_user

URL = "/api/v1/listings"


@pytest.fixture
def seller(db: Session) -> User:
    user = make_user(db, "seller")
    user.company_code = "SELL"
    user.company_name = "Seller Co"
    db.commit()
    return user


def only_listing(client: TestClient, query: str = "") -> dict[str, Any]:
    body = client.get(URL + query).json()
    assert body["count"] == len(body["listings"]) == 1
    listing: dict[str, Any] = body["listings"][0]
    return listing


def test_response_shape_is_frozen(client: TestClient, db: Session, seller: User) -> None:
    db.add(Exchange(material_ticker="DW", exchange_code="NC1", price_ask=98.7))
    synced = datetime(2026, 12, 31, 3, 12, 44, 999)
    listing = add_listing(
        db, seller, material_ticker="DW", price_type=PriceType.CX_RELATIVE, price_value=-12.5,
        price_exchange="NC1", storage_id="s1", storage_name="Moria Station", quantity=1,
        available_quantity=4200, stock_synced_at=synced, notes="Hello",
        created_at=synced, updated_at=synced, expires_at=datetime(2999, 1, 1),
    )

    body = client.get(URL).json()

    assert set(body) == {"count", "generated_at", "cx_prices_synced_at", "listings"}
    assert body["generated_at"].endswith("Z") and body["cx_prices_synced_at"].endswith("Z")
    assert body["listings"] == [{
        "id": listing.public_id,
        "material": "DW",
        "quantity": {"amount": 4200, "source": "fio", "synced_at": "2026-12-31T03:12:44Z"},
        "stock_status": "in_stock",
        "price": {
            "type": "cx_relative", "amount": 86.36, "currency": "NCC",
            "exchange": "NC1", "offset": -12.5, "offset_type": "percent",
        },
        "location": {"name": "Moria Station", "natural_id": "MOR"},
        "seller": {
            "username": "seller", "company_code": "SELL",
            "company_name": "Seller Co", "managing_director": None,
        },
        "notes": "Hello",
        "created_at": "2026-12-31T03:12:44Z",
        "updated_at": "2026-12-31T03:12:44Z",
        "expires_at": "2999-01-01T00:00:00Z",
    }]


def test_the_database_id_is_never_published(client: TestClient, db: Session, seller: User) -> None:
    listing = add_listing(db, seller)

    published = only_listing(client)["id"]

    assert published == listing.public_id
    assert published != str(listing.id) and len(published) == 16


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"price_type": PriceType.ABSOLUTE, "price_value": 149.99}, ("fixed", 149.99, None)),
        # The site shows a zero or blank fixed price as "Contact me".
        ({"price_type": PriceType.ABSOLUTE, "price_value": 0}, ("contact", None, None)),
        ({"price_type": PriceType.CONTACT_ME}, ("contact", None, None)),
        # An exchange left over from an earlier CX price says nothing about a fixed one.
        ({"price_type": PriceType.ABSOLUTE, "price_value": 5, "price_exchange": "NC1"}, ("fixed", 5, None)),
        ({"price_type": PriceType.CX_RELATIVE, "price_value": -10}, ("cx_relative", None, None)),
        ({"price_type": PriceType.CX_RELATIVE, "price_value": 10, "price_exchange": "AI1"}, ("cx_relative", 110, "AIC")),
        # Known exchange, but nothing on sale there.
        ({"price_type": PriceType.CX_RELATIVE, "price_value": 10, "price_exchange": "IC1"}, ("cx_relative", None, "ICA")),
        # An offset that would make the price negative gives no price.
        (
            {"price_type": PriceType.CX_RELATIVE, "price_value": -500, "price_cx_is_absolute": True, "price_exchange": "AI1"},
            ("cx_relative", None, "AIC"),
        ),
    ],
)
def test_price(
    client: TestClient, db: Session, seller: User, fields: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    db.add(Exchange(material_ticker="RAT", exchange_code="AI1", price_ask=100))
    add_listing(db, seller, **fields)

    price = only_listing(client)["price"]

    assert (price["type"], price["amount"], price["currency"]) == expected


@pytest.mark.parametrize(
    ("quantity", "status"), [(None, "unknown"), (0, "out"), (10, "low"), (11, "in_stock")]
)
def test_stock_status_is_always_stated(
    client: TestClient, db: Session, seller: User, quantity: int | None, status: str
) -> None:
    add_listing(db, seller, quantity=quantity)

    listing = only_listing(client)

    assert listing["stock_status"] == status
    assert listing["quantity"] == {"amount": quantity, "source": "manual", "synced_at": None}


@pytest.mark.parametrize(
    ("typed", "natural_id"),
    [
        ("griffonstone", "AB-123c"),
        ("ab-123C", "AB-123c"),
        ("NC1", "MOR"),
        ("mor", "MOR"),
        ("Hubur Station", "HUB"),
        ("Ask me", None),
        ("Twin", None),
    ],
)
def test_location_is_resolved_when_it_is_a_real_place(
    client: TestClient, db: Session, seller: User, typed: str, natural_id: str | None
) -> None:
    for name, planet_id in [("Griffonstone", "AB-123c"), ("Twin", "AA-001a"), ("Twin", "BB-002b")]:
        db.add(Planet(planet_id=planet_id, natural_id=planet_id, name=name, is_station=0))
    add_listing(db, seller, location=typed)

    assert only_listing(client)["location"] == {"name": typed, "natural_id": natural_id}


def test_listing_without_a_location(client: TestClient, db: Session, seller: User) -> None:
    add_listing(db, seller)

    assert only_listing(client)["location"] is None


def test_filters_match_the_browse_page_and_expired_listings_are_left_out(
    client: TestClient, db: Session, seller: User
) -> None:
    add_listing(db, seller, material_ticker="RAT", location="Moria Station")
    add_listing(db, seller, material_ticker="DW", location="Antares Station")
    add_listing(db, seller, material_ticker="FE", expires_at=datetime.now() - timedelta(days=3))

    def materials(query: str) -> set[str]:
        return {listing["material"] for listing in client.get(URL + query).json()["listings"]}

    assert materials("") == {"RAT", "DW"}
    assert materials("?material=rat, dw") == {"RAT", "DW"}
    assert materials("?material=dw") == {"DW"}
    assert materials("?location=moria") == {"RAT"}
    assert materials("?material=FE") == set()


def test_any_site_may_read_it_and_answers_are_cacheable(client: TestClient) -> None:
    response = client.get(URL, headers={"Origin": "https://tool.example"})

    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers
    assert response.headers["cache-control"] == "public, max-age=60"


def test_cross_origin_access_stops_at_the_api(client: TestClient) -> None:
    response = client.get("/listings/", headers={"Origin": "https://tool.example"})

    assert "access-control-allow-origin" not in response.headers


def test_a_session_changes_nothing(client: TestClient, db: Session, seller: User) -> None:
    add_listing(db, seller, quantity=5)
    anonymous = client.get(URL).json()["listings"]
    log_in_as(client, seller)

    response = client.get(URL)

    assert response.json()["listings"] == anonymous
    assert "set-cookie" not in response.headers


def test_it_is_read_only(client: TestClient) -> None:
    assert client.post(URL).status_code == 405


def test_rate_limit_answers_in_json_and_readable_by_the_calling_site(client: TestClient) -> None:
    for _ in range(60):
        assert client.get(URL).status_code == 200

    response = client.get(URL, headers={"Origin": "https://tool.example"})

    assert response.status_code == 429
    assert "Rate limit" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == "*"


def test_requests_are_counted_apart_from_page_views(client: TestClient, db: Session) -> None:
    client.get(URL)

    assert {stat.metric: stat.value for stat in db.query(UsageStats)} == {"api_requests": 1}


def test_only_the_public_api_is_described(client: TestClient) -> None:
    assert set(client.get("/api/v1/openapi.json").json()["paths"]) == {"/listings"}
    assert client.get("/openapi.json").status_code == 404
