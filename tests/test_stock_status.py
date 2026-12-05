"""
Rule R1: one stock status rule for every badge, dot, coloured quantity and sort.

A listing is judged on its FIO-derived available_quantity when linked to a FIO
storage, otherwise on its typed-in quantity. 0 is OUT, up to the threshold is
LOW, above it IN STOCK, and an unknown quantity has no status at all.
"""

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import BundleStockMode, Listing
from app.utils import LISTING_STATUS_ORDER, get_bundle_stock_status, get_stock_status

from .conftest import add_bundle, add_listing, log_in_as, make_user

# Quantity -> expected status, with the default listing threshold of 10.
LISTING_MATRIX = [
    (0, "out"),
    (1, "low"),
    (10, "low"),
    (11, "in_stock"),
    (None, None),
]

# The HTML each status produces in the wide badge and the narrow quantity.
BADGE_CLASS = {"out": "status-badge out", "low": "status-badge low", "in_stock": "status-badge instock"}
NARROW_QTY_CLASS = {"out": "qty-out", "low": "qty-low", "in_stock": "qty-ok", None: "qty-neutral"}

# A conflicting figure in the field the rule must ignore, so a test fails if
# the wrong field is read.
DECOY = 500


def linked_fields(quantity: Optional[int]) -> dict[str, Any]:
    return {"storage_id": "store-1", "storage_name": "Moria", "available_quantity": quantity, "quantity": DECOY}


def unlinked_fields(quantity: Optional[int]) -> dict[str, Any]:
    return {"storage_id": None, "quantity": quantity, "available_quantity": DECOY}


def table_body(html: str) -> str:
    """The listing/bundle rows only, so page chrome cannot satisfy an assertion."""
    return html.split("<tbody", 1)[1].split("</tbody>", 1)[0]


def assert_status_rendered(body: str, status: Optional[str]) -> None:
    for name, css in BADGE_CLASS.items():
        assert (css in body) == (name == status), f"{css!r} presence wrong for {status!r}"
    assert ("status-dot" in body) == (status is not None)
    assert f"qty-value {NARROW_QTY_CLASS[status]} show-narrow" in body


@pytest.mark.parametrize("make_fields", [linked_fields, unlinked_fields], ids=["linked", "unlinked"])
@pytest.mark.parametrize(("quantity", "expected"), LISTING_MATRIX)
def test_listing_status_function(
    db: Session, make_fields: Any, quantity: Optional[int], expected: Optional[str]
) -> None:
    listing = add_listing(db, make_user(db, "alice"), **make_fields(quantity))

    assert get_stock_status(listing) == expected


@pytest.mark.parametrize("make_fields", [linked_fields, unlinked_fields], ids=["linked", "unlinked"])
@pytest.mark.parametrize(("quantity", "expected"), LISTING_MATRIX)
def test_browse_page_shows_listing_status(
    client: TestClient, db: Session, make_fields: Any, quantity: Optional[int], expected: Optional[str]
) -> None:
    add_listing(db, make_user(db, "alice"), **make_fields(quantity))

    body = table_body(client.get("/listings/").text)

    assert_status_rendered(body, expected)


@pytest.mark.parametrize("make_fields", [linked_fields, unlinked_fields], ids=["linked", "unlinked"])
@pytest.mark.parametrize(("quantity", "expected"), LISTING_MATRIX)
def test_dashboard_inventory_shows_listing_status(
    client: TestClient, db: Session, make_fields: Any, quantity: Optional[int], expected: Optional[str]
) -> None:
    # No API key, so the dashboard's FIO sync is skipped and the stored
    # figures are what is shown.
    user = make_user(db, "alice")
    user.fio_api_key = None
    db.commit()
    add_listing(db, user, **make_fields(quantity))
    log_in_as(client, user)

    body = client.get("/api/dashboard/inventory").text

    for name, css in BADGE_CLASS.items():
        assert (css in body) == (name == expected)
    assert ("status-dot" in body) == (expected is not None)


def test_listing_threshold_is_per_listing(db: Session) -> None:
    listing = add_listing(db, make_user(db, "alice"), quantity=20, low_stock_threshold=25)

    assert get_stock_status(listing) == "low"


def test_listing_without_threshold_uses_ten(db: Session) -> None:
    user = make_user(db, "alice")

    assert get_stock_status(add_listing(db, user, quantity=10, low_stock_threshold=None)) == "low"
    assert get_stock_status(add_listing(db, user, quantity=11, low_stock_threshold=None)) == "in_stock"


# --- Bundles ---------------------------------------------------------------

# (stock_mode, quantity field, threshold, quantity, expected)
BUNDLE_MATRIX = [
    (BundleStockMode.MANUAL, "quantity", None, 0, "out"),
    (BundleStockMode.MANUAL, "quantity", None, 1, "in_stock"),
    (BundleStockMode.MANUAL, "quantity", None, None, None),
    (BundleStockMode.MANUAL, "quantity", 5, 5, "low"),
    (BundleStockMode.MANUAL, "quantity", 5, 6, "in_stock"),
    (BundleStockMode.FIO_SYNC, "available_quantity", None, 0, "out"),
    (BundleStockMode.FIO_SYNC, "available_quantity", None, 1, "in_stock"),
    (BundleStockMode.FIO_SYNC, "available_quantity", None, None, None),
    (BundleStockMode.FIO_SYNC, "available_quantity", 5, 1, "low"),
    (BundleStockMode.FIO_SYNC, "available_quantity", 5, 6, "in_stock"),
    (BundleStockMode.UNLIMITED, "quantity", 5, 0, None),
    (BundleStockMode.MADE_TO_ORDER, "quantity", 5, 0, None),
]


@pytest.mark.parametrize(("mode", "field", "threshold", "quantity", "expected"), BUNDLE_MATRIX)
def test_bundle_status_function(
    db: Session,
    mode: BundleStockMode,
    field: str,
    threshold: Optional[int],
    quantity: Optional[int],
    expected: Optional[str],
) -> None:
    bundle = add_bundle(
        db, make_user(db, "alice"), stock_mode=mode, low_stock_threshold=threshold, **{field: quantity}
    )

    assert get_bundle_stock_status(bundle) == expected


@pytest.mark.parametrize(
    ("mode", "field", "threshold", "quantity", "expected"),
    [row for row in BUNDLE_MATRIX if row[0] in (BundleStockMode.MANUAL, BundleStockMode.FIO_SYNC)],
)
def test_browse_page_shows_bundle_status(
    client: TestClient,
    db: Session,
    mode: BundleStockMode,
    field: str,
    threshold: Optional[int],
    quantity: Optional[int],
    expected: Optional[str],
) -> None:
    add_bundle(db, make_user(db, "alice"), stock_mode=mode, low_stock_threshold=threshold, **{field: quantity})

    body = table_body(client.get("/bundles/").text)

    for name, css in BADGE_CLASS.items():
        assert (css in body) == (name == expected)
    assert ("status-dot" in body) == (expected is not None)


def test_browse_page_keeps_unlimited_and_mto_badges(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_bundle(db, user, name="Endless", stock_mode=BundleStockMode.UNLIMITED)
    add_bundle(db, user, name="Bespoke", stock_mode=BundleStockMode.MADE_TO_ORDER)

    body = table_body(client.get("/bundles/").text)

    assert "status-badge unlimited" in body
    assert "status-badge mto" in body
    assert "status-badge instock" not in body


# --- Sorting ---------------------------------------------------------------

def listing_order(html: str, tickers: list[str]) -> list[str]:
    """The given tickers in the order their rows appear on the page."""
    body = table_body(html)
    return sorted(tickers, key=lambda ticker: body.index(f'data-copy="{ticker}"'))


def make_status_mix(db: Session) -> list[Listing]:
    """One listing per status, mixing linked and manual listings."""
    user = make_user(db, "alice")
    return [
        add_listing(db, user, material_ticker="OUTM", quantity=0),
        add_listing(db, user, material_ticker="OUTF", **linked_fields(0)),
        add_listing(db, user, material_ticker="LOWM", quantity=3),
        add_listing(db, user, material_ticker="INM", quantity=50),
        add_listing(db, user, material_ticker="INF", **linked_fields(50)),
        add_listing(db, user, material_ticker="UNKM", quantity=None),
    ]


def test_default_sort_orders_by_status_including_manual_listings(client: TestClient, db: Session) -> None:
    make_status_mix(db)

    order = listing_order(client.get("/listings/").text, ["OUTM", "OUTF", "LOWM", "INM", "INF", "UNKM"])

    # In stock first, then low, then unknown, then out.
    assert set(order[:2]) == {"INM", "INF"}
    assert order[2] == "LOWM"
    assert order[3] == "UNKM"
    assert set(order[4:]) == {"OUTM", "OUTF"}


def test_status_sort_descending_puts_out_of_stock_first(client: TestClient, db: Session) -> None:
    make_status_mix(db)

    order = listing_order(
        client.get("/listings/?sort=status:desc").text, ["OUTM", "OUTF", "LOWM", "INM", "INF", "UNKM"]
    )

    assert set(order[:2]) == {"OUTM", "OUTF"}
    assert order[2] == "UNKM"


def test_quantity_sort_uses_the_effective_quantity(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user, material_ticker="AAA", quantity=5, available_quantity=900)
    add_listing(db, user, material_ticker="BBB", **linked_fields(7))
    add_listing(db, user, material_ticker="CCC", quantity=9)

    order = listing_order(client.get("/listings/?sort=quantity:asc").text, ["AAA", "BBB", "CCC"])

    assert order == ["AAA", "BBB", "CCC"]


def test_sql_status_order_matches_python_rule(db: Session) -> None:
    """The SQL sort key and get_stock_status must agree on every listing."""
    make_status_mix(db)
    rank_of_status = {"in_stock": 0, "low": 1, None: 2, "out": 3}

    for listing, rank in db.query(Listing, LISTING_STATUS_ORDER).all():
        assert rank == rank_of_status[get_stock_status(listing)], listing.material_ticker
