"""JSON import through POST /data/import, and the export it must round-trip with."""

import json
from datetime import datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import (
    Bundle,
    BundleItem,
    BundleStockMode,
    Listing,
    ListingType,
    PriceType,
    User,
)
from app.routers.data import MAX_IMPORT_BYTES

from .conftest import get_csrf_token, log_in_as, make_user

JsonValue = Any


def listings_file(*listings: JsonValue) -> dict[str, JsonValue]:
    return {"type": "prunderground-listings", "version": "1.0", "listings": list(listings)}


def bundles_file(*bundles: JsonValue) -> dict[str, JsonValue]:
    return {"type": "prunderground-bundles", "version": "1.0", "bundles": list(bundles)}


def good_listing(ticker: str = "RAT", **overrides: JsonValue) -> dict[str, JsonValue]:
    return {"material_ticker": ticker, "quantity": 5, "price_type": "contact_me", **overrides}


def good_bundle(bundle_name: str = "Starter", **overrides: JsonValue) -> dict[str, JsonValue]:
    return {"name": bundle_name, "items": [{"material_ticker": "RAT", "quantity": 2}], **overrides}


def upload(
    browser: TestClient, payload: bytes | JsonValue, mode: str = "merge_update"
) -> httpx.Response:
    """Upload a file the way the account page's form does, with a valid CSRF token."""
    content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return browser.post(
        "/data/import",
        data={"mode": mode, "csrf_token": get_csrf_token(browser)},
        files={"file": ("import.json", content, "application/json")},
    )


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice")
    log_in_as(client, user)
    return user


def add_listing(db: Session, user_id: int, ticker: str, quantity: int = 1) -> int:
    listing = Listing(
        user_id=user_id,
        material_ticker=ticker,
        quantity=quantity,
        price_type=PriceType.CONTACT_ME,
    )
    db.add(listing)
    db.commit()
    return listing.id


def add_bundle(db: Session, user_id: int, name: str) -> int:
    bundle = Bundle(user_id=user_id, name=name)
    bundle.items = [BundleItem(material_ticker="RAT", quantity=1)]
    db.add(bundle)
    db.commit()
    return bundle.id


def listing_tickers(db: Session, user_id: int) -> list[str]:
    db.expire_all()
    rows = db.query(Listing).filter(Listing.user_id == user_id).order_by(Listing.id)
    return [row.material_ticker for row in rows]


def bundle_names(db: Session, user_id: int) -> list[str]:
    db.expire_all()
    rows = db.query(Bundle).filter(Bundle.user_id == user_id).order_by(Bundle.id)
    return [row.name for row in rows]


# --- Rule 1: wrong types never reach the database ---------------------------------


def test_listing_with_text_quantity_is_rejected_and_browse_pages_survive(
    client: TestClient, db: Session, alice: User
) -> None:
    response = upload(client, listings_file(good_listing("RAT", quantity="x"), good_listing("H2O")))

    assert response.status_code == 200
    body = response.json()
    assert body["invalid"] == 1
    error = body["errors"][0]
    assert (error["section"], error["index"], error["label"]) == ("listings", 0, "RAT")
    assert "quantity" in error["message"]
    assert listing_tickers(db, alice.id) == ["H2O"]
    assert client.get("/listings/").status_code == 200
    assert client.get("/bundles/").status_code == 200


def test_bundle_with_text_quantity_is_rejected_and_browse_pages_survive(
    client: TestClient, db: Session, alice: User
) -> None:
    response = upload(
        client, bundles_file(good_bundle("Bad", quantity="xyz"), good_bundle("Good"))
    )

    assert response.status_code == 200
    body = response.json()
    assert body["invalid"] == 1
    error = body["errors"][0]
    assert (error["section"], error["index"], error["label"]) == ("bundles", 0, "Bad")
    assert "quantity" in error["message"]
    assert bundle_names(db, alice.id) == ["Good"]
    assert client.get("/listings/").status_code == 200
    assert client.get("/bundles/").status_code == 200


# --- Rules 2 and 3: strict typing and ranges ---------------------------------------------


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"quantity": "5"},
        {"price_type": "absolute", "price_value": "5"},
        {"reserve_quantity": "5"},
        {"quantity": True},
        {"reserve_quantity": False},
        {"low_stock_threshold": True},
        {"price_cx_is_absolute": 1},
    ],
    ids=[
        "numeric-string-quantity",
        "numeric-string-price",
        "numeric-string-reserve",
        "bool-quantity",
        "bool-reserve",
        "bool-threshold",
        "int-as-bool",
    ],
)
def test_listing_values_are_not_coerced_between_types(
    client: TestClient, db: Session, alice: User, bad_fields: dict[str, JsonValue]
) -> None:
    response = upload(client, listings_file(good_listing(**bad_fields), good_listing("H2O")))

    assert response.json()["invalid"] == 1
    assert listing_tickers(db, alice.id) == ["H2O"]


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"quantity": "5"},
        {"price": "5"},
        {"quantity": True},
        {"ready_quantity": True},
    ],
    ids=["numeric-string-quantity", "numeric-string-price", "bool-quantity", "bool-ready"],
)
def test_bundle_values_are_not_coerced_between_types(
    client: TestClient, db: Session, alice: User, bad_fields: dict[str, JsonValue]
) -> None:
    response = upload(client, bundles_file(good_bundle("Bad", **bad_fields), good_bundle("Good")))

    assert response.json()["invalid"] == 1
    assert bundle_names(db, alice.id) == ["Good"]


def test_bundle_item_quantity_must_be_a_real_integer(
    client: TestClient, db: Session, alice: User
) -> None:
    bad_items = [{"material_ticker": "RAT", "quantity": "2"}]
    response = upload(client, bundles_file(good_bundle("Bad", items=bad_items), good_bundle("Good")))

    assert response.json()["invalid"] == 1
    assert bundle_names(db, alice.id) == ["Good"]


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"quantity": -1},
        {"reserve_quantity": -1},
        {"price_type": "absolute", "price_value": -0.5},
        {"price_exchange": "XX9"},
        {"price_type": "barter"},
        {"listing_type": "forever"},
        {"location": "L" * 51},
        {"material_ticker": "T" * 11},
        {"material_ticker": "   "},
        {"expires_at": "not a date"},
    ],
    ids=[
        "negative-quantity",
        "negative-reserve",
        "negative-absolute-price",
        "unknown-exchange",
        "unknown-price-type",
        "unknown-listing-type",
        "location-51-chars",
        "ticker-11-chars",
        "blank-ticker",
        "unparseable-expiry",
    ],
)
def test_out_of_range_listing_values_are_rejected(
    client: TestClient, db: Session, alice: User, bad_fields: dict[str, JsonValue]
) -> None:
    response = upload(client, listings_file(good_listing("RAT", **bad_fields), good_listing("H2O")))

    assert response.json()["invalid"] == 1
    assert listing_tickers(db, alice.id) == ["H2O"]


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"quantity": -1},
        {"price": -1},
        {"currency": "USD"},
        {"stock_mode": "psychic"},
        {"listing_type": "forever"},
        {"location": "L" * 51},
        {"name": "N" * 101},
        {"name": ""},
        {"items": []},
        {"items": [{"material_ticker": "T" * 11}]},
        {"items": [{"material_ticker": "RAT", "quantity": 0}]},
    ],
    ids=[
        "negative-quantity",
        "negative-price",
        "unknown-currency",
        "unknown-stock-mode",
        "unknown-listing-type",
        "location-51-chars",
        "name-101-chars",
        "empty-name",
        "no-items",
        "item-ticker-11-chars",
        "item-quantity-zero",
    ],
)
def test_out_of_range_bundle_values_are_rejected(
    client: TestClient, db: Session, alice: User, bad_fields: dict[str, JsonValue]
) -> None:
    response = upload(client, bundles_file(good_bundle("Bad", **bad_fields), good_bundle("Good")))

    assert response.json()["invalid"] == 1
    assert bundle_names(db, alice.id) == ["Good"]


def test_negative_cx_relative_price_is_allowed_because_it_is_an_offset(
    client: TestClient, db: Session, alice: User
) -> None:
    response = upload(
        client,
        listings_file(
            good_listing(price_type="cx_relative", price_value=-10, price_exchange="NC1")
        ),
    )

    assert response.status_code == 200
    assert response.json()["added"] == 1


# --- Rule 4: malformed structure never produces a 500 -----------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        [],
        [{"type": "prunderground-listings"}],
        "just a string",
        42,
        None,
        {"type": "prunderground-listings", "version": "1.0", "listings": "RAT"},
        {"type": "prunderground-listings", "version": "1.0", "listings": {"a": 1}},
        {"type": "prunderground-bundles", "version": "1.0", "bundles": 7},
        {"type": "prunderground-listings", "version": "1.0"},
        {"type": "prunderground-listings", "version": 1.0, "listings": []},
        {"type": "something-else", "version": "1.0"},
        {"version": "1.0"},
    ],
    ids=[
        "top-level-array",
        "top-level-array-of-object",
        "top-level-string",
        "top-level-number",
        "top-level-null",
        "listings-is-string",
        "listings-is-object",
        "bundles-is-number",
        "listings-missing",
        "version-not-a-string",
        "unknown-type",
        "type-missing",
    ],
)
def test_structurally_wrong_file_is_refused_with_400(
    client: TestClient, db: Session, alice: User, payload: JsonValue
) -> None:
    response = upload(client, payload)

    assert response.status_code == 400
    assert listing_tickers(db, alice.id) == []


@pytest.mark.parametrize("junk", [1, "RAT", None, [1], True], ids=["int", "string", "null", "list", "bool"])
def test_non_object_entries_are_reported_not_crashed_on(
    client: TestClient, db: Session, alice: User, junk: JsonValue
) -> None:
    response = upload(client, listings_file(junk, good_listing("H2O")))

    assert response.status_code == 200
    assert response.json()["invalid"] == 1
    assert response.json()["errors"][0]["index"] == 0
    assert listing_tickers(db, alice.id) == ["H2O"]


def test_file_of_only_non_object_listings_is_refused_with_400(
    client: TestClient, db: Session, alice: User
) -> None:
    response = upload(client, listings_file(1, "x", None))

    assert response.status_code == 400
    assert listing_tickers(db, alice.id) == []


@pytest.mark.parametrize("junk", [1, "RAT", None, [1]], ids=["int", "string", "null", "list"])
def test_non_object_bundle_entries_and_items_are_reported_not_crashed_on(
    client: TestClient, db: Session, alice: User, junk: JsonValue
) -> None:
    response = upload(
        client,
        bundles_file(junk, good_bundle("BadItems", items=[junk]), good_bundle("Good")),
    )

    assert response.status_code == 200
    assert response.json()["invalid"] == 2
    assert bundle_names(db, alice.id) == ["Good"]


def test_bundle_items_that_are_not_a_list_are_reported_not_crashed_on(
    client: TestClient, db: Session, alice: User
) -> None:
    response = upload(client, bundles_file(good_bundle("Bad", items="RAT"), good_bundle("Good")))

    assert response.status_code == 200
    assert response.json()["invalid"] == 1


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00", b""], ids=["bad-json", "bad-utf8", "empty"])
def test_unreadable_file_is_refused_with_400(
    client: TestClient, alice: User, content: bytes
) -> None:
    assert upload(client, content).status_code == 400


def test_unknown_mode_is_refused_with_400(client: TestClient, alice: User) -> None:
    assert upload(client, listings_file(good_listing()), mode="obliterate").status_code == 400


# --- Rule 5: replace is all-or-nothing ----------------------------------------------------------


def test_replace_with_one_invalid_record_changes_nothing(
    client: TestClient, db: Session, alice: User
) -> None:
    add_listing(db, alice.id, "OLD")
    add_bundle(db, alice.id, "Old bundle")
    payload = {
        "type": "prunderground-backup",
        "version": "1.0",
        "listings": [good_listing("NEW"), good_listing("BAD", quantity="x")],
        "bundles": [good_bundle("New bundle")],
    }

    response = upload(client, payload, mode="replace")

    assert response.status_code == 400
    assert listing_tickers(db, alice.id) == ["OLD"]
    assert bundle_names(db, alice.id) == ["Old bundle"]


# --- Rule 6: replace and isolation between users --------------------------------------------


@pytest.mark.parametrize("mode", ["replace", "merge_add", "merge_update"])
def test_import_never_touches_another_users_rows(
    client: TestClient, db: Session, alice: User, mode: str
) -> None:
    bob = make_user(db, "bob")
    add_listing(db, bob.id, "RAT", quantity=99)
    add_bundle(db, bob.id, "Starter")
    payload = {
        "type": "prunderground-backup",
        "version": "1.0",
        "listings": [good_listing("RAT", quantity=1)],
        "bundles": [good_bundle("Starter")],
    }

    assert upload(client, payload, mode=mode).status_code == 200

    db.expire_all()
    assert db.query(Listing).filter(Listing.user_id == bob.id).one().quantity == 99
    assert bundle_names(db, bob.id) == ["Starter"]
    assert db.query(Bundle).filter(Bundle.user_id == bob.id).one().items[0].quantity == 1


def test_replace_with_valid_file_swaps_the_users_rows(
    client: TestClient, db: Session, alice: User
) -> None:
    add_listing(db, alice.id, "OLD")
    add_bundle(db, alice.id, "Old bundle")
    payload = {
        "type": "prunderground-backup",
        "version": "1.0",
        "listings": [good_listing("NEW")],
        "bundles": [good_bundle("New bundle")],
    }

    response = upload(client, payload, mode="replace")

    assert response.status_code == 200
    assert response.json()["deleted"] == 2
    assert listing_tickers(db, alice.id) == ["NEW"]
    assert bundle_names(db, alice.id) == ["New bundle"]


def test_replace_leaves_a_section_the_backup_omits_alone(
    client: TestClient, db: Session, alice: User
) -> None:
    add_bundle(db, alice.id, "Keep me")

    upload(client, {"type": "prunderground-backup", "version": "1.0", "listings": [good_listing()]}, mode="replace")

    assert bundle_names(db, alice.id) == ["Keep me"]


# --- Rule 7: merge_update applies the valid and reports the rest ---------------------------------


def test_merge_update_applies_valid_records_and_reports_invalid_ones(
    client: TestClient, db: Session, alice: User
) -> None:
    add_listing(db, alice.id, "RAT", quantity=1)
    payload = listings_file(
        good_listing("RAT", quantity=50),
        good_listing("H2O"),
        good_listing("BAD1", quantity=-3),
        good_listing("BAD2", price_exchange="ZZZ"),
    )

    response = upload(client, payload, mode="merge_update")

    assert response.status_code == 200
    body = response.json()
    assert (body["added"], body["updated"], body["invalid"]) == (1, 1, 2)
    assert [e["label"] for e in body["errors"]] == ["BAD1", "BAD2"]
    assert listing_tickers(db, alice.id) == ["RAT", "H2O"]
    assert db.query(Listing).filter(Listing.material_ticker == "RAT").one().quantity == 50


def test_merge_update_only_changes_fields_present_in_the_file(
    client: TestClient, db: Session, alice: User
) -> None:
    listing_id = add_listing(db, alice.id, "RAT", quantity=1)
    listing = db.get(Listing, listing_id)
    assert listing is not None
    listing.location = "Montem"
    db.commit()

    upload(client, listings_file({"material_ticker": "RAT", "quantity": 7}))

    db.expire_all()
    updated = db.get(Listing, listing_id)
    assert updated is not None
    assert (updated.quantity, updated.location) == (7, "Montem")


# --- Rule 8: merge_add never overwrites -------------------------------------------------------------


def test_merge_add_skips_a_ticker_the_user_already_lists(
    client: TestClient, db: Session, alice: User
) -> None:
    listing_id = add_listing(db, alice.id, "RAT", quantity=1)

    response = upload(client, listings_file(good_listing("RAT", quantity=500), good_listing("H2O")), mode="merge_add")

    body = response.json()
    assert (body["added"], body["skipped"], body["updated"]) == (1, 1, 0)
    db.expire_all()
    existing = db.get(Listing, listing_id)
    assert existing is not None
    assert existing.quantity == 1


# --- Rule 9: the user block is not imported -----------------------------------------------------------


def test_backup_user_block_cannot_change_company_name_or_discord_id(
    client: TestClient, db: Session, alice: User
) -> None:
    alice.company_name = "Real Name"
    db.commit()
    payload = {
        "type": "prunderground-backup",
        "version": "1.0",
        "user": {"fio_username": "mallory", "company_name": "Forged", "discord_id": "123456"},
        "listings": [good_listing()],
    }

    assert upload(client, payload).status_code == 200

    db.expire_all()
    refreshed = db.get(User, alice.id)
    assert refreshed is not None
    assert (refreshed.fio_username, refreshed.company_name, refreshed.discord_id) == (
        "alice",
        "Real Name",
        None,
    )


# --- Rule 10: expiry timestamps are stored as naive UTC ----------------------------------------------------


@pytest.mark.parametrize(
    "written, stored",
    [
        ("2026-12-31T10:00:00+10:00", datetime(2026, 12, 31, 0, 0, 0)),
        ("2026-12-31T10:00:00Z", datetime(2026, 12, 31, 10, 0, 0)),
        ("2026-12-31T10:00:00", datetime(2026, 12, 31, 10, 0, 0)),
    ],
    ids=["positive-offset", "zulu", "naive-taken-as-utc"],
)
def test_expires_at_is_stored_as_naive_utc(
    client: TestClient, db: Session, alice: User, written: str, stored: datetime
) -> None:
    response = upload(client, listings_file(good_listing(listing_type="special", expires_at=written)))

    assert response.status_code == 200
    db.expire_all()
    assert db.query(Listing).one().expires_at == stored


# --- Rule 11: size limit --------------------------------------------------------------------------------------


def test_upload_over_the_size_limit_is_refused_with_413_and_changes_nothing(
    client: TestClient, db: Session, alice: User
) -> None:
    padding = " " * (MAX_IMPORT_BYTES + 1)
    oversized = json.dumps(listings_file(good_listing())).encode() + padding.encode()

    response = upload(client, oversized, mode="replace")

    assert response.status_code == 413
    assert listing_tickers(db, alice.id) == []


def test_upload_exactly_at_the_size_limit_is_accepted(
    client: TestClient, alice: User
) -> None:
    body = json.dumps(listings_file(good_listing())).encode()
    at_limit = body + b" " * (MAX_IMPORT_BYTES - len(body))

    assert upload(client, at_limit).status_code == 200


# --- Rule 12: export then import is lossless ---------------------------------------------------------------------


def test_backup_export_survives_a_replace_import_unchanged(
    client: TestClient, db: Session, alice: User
) -> None:
    db.add_all(
        [
            Listing(
                user_id=alice.id,
                material_ticker="RAT",
                quantity=12,
                price_type=PriceType.CX_RELATIVE,
                price_value=-7.5,
                price_exchange="NC1",
                price_cx_is_absolute=True,
                location="Montem",
                storage_id="store-1",
                storage_name="Montem base",
                reserve_quantity=3,
                low_stock_threshold=4,
                listing_type=ListingType.SPECIAL,
                notes="Fresh batch",
                expires_at=datetime(2027, 1, 2, 3, 4, 5),
            ),
            Listing(
                user_id=alice.id,
                material_ticker="H2O",
                quantity=None,
                price_type=PriceType.ABSOLUTE,
                price_value=18.25,
            ),
        ]
    )
    bundle = Bundle(
        user_id=alice.id,
        name="Starter pack",
        description="Everything to begin",
        quantity=6,
        price=1234.5,
        currency="NCC",
        location="Antares",
        listing_type=ListingType.SPECIAL,
        expires_at=datetime(2027, 2, 3, 4, 5, 6),
        notes="Limited",
        stock_mode=BundleStockMode.FIO_SYNC,
        storage_id="store-2",
        storage_name="Antares store",
        ready_quantity=2,
        low_stock_threshold=1,
    )
    bundle.items = [BundleItem(material_ticker="RAT", quantity=4), BundleItem(material_ticker="DW", quantity=1)]
    db.add(bundle)
    db.commit()

    first = client.get("/data/export/backup")
    assert first.status_code == 200
    response = upload(client, first.content, mode="replace")
    assert response.status_code == 200, response.text
    second = client.get("/data/export/backup")

    def without_timestamp(export: httpx.Response) -> dict[str, JsonValue]:
        # exported_at is the moment of export, so it legitimately differs.
        data = export.json()
        del data["exported_at"]
        return data

    assert without_timestamp(second) == without_timestamp(first)
    assert first.json()["listings"][0]["quantity"] == 12  # the export really holds the data


# --- Rule 13: login required ---------------------------------------------------------------------------------------


def test_import_without_a_session_is_refused_and_writes_nothing(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")

    response = upload(client, listings_file(good_listing()))

    assert not response.is_success
    assert listing_tickers(db, user.id) == []
