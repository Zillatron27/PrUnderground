"""Users may only change their own listings and bundles."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Bundle, Listing, PriceType

from .conftest import log_in_as, make_user, post_form

LISTING_FORM = {
    "material_ticker": "HACKED",
    "price_type": "contact_me",
    "listing_type": "standing",
}
BUNDLE_FORM = {
    "name": "Hacked",
    "item_ticker_0": "RAT",
    "item_qty_0": "1",
}


def make_listing(db: Session, owner_id: int) -> Listing:
    listing = Listing(
        user_id=owner_id, material_ticker="RAT", price_type=PriceType.CONTACT_ME
    )
    db.add(listing)
    db.commit()
    db.refresh(listing)
    return listing


def make_bundle(db: Session, owner_id: int) -> Bundle:
    bundle = Bundle(user_id=owner_id, name="Starter pack")
    db.add(bundle)
    db.commit()
    db.refresh(bundle)
    return bundle


@pytest.fixture
def intruder_client(client: TestClient, db: Session) -> TestClient:
    """A client logged in as user B, who owns nothing."""
    log_in_as(client, make_user(db, "bob"))
    return client


def test_other_user_cannot_edit_a_listing(
    intruder_client: TestClient, db: Session
) -> None:
    listing = make_listing(db, make_user(db, "alice").id)

    response = post_form(intruder_client, f"/listings/{listing.id}/edit", LISTING_FORM)

    assert response.status_code == 403
    db.expire_all()
    assert db.get(Listing, listing.id).material_ticker == "RAT"


def test_other_user_cannot_delete_a_listing(
    intruder_client: TestClient, db: Session
) -> None:
    listing = make_listing(db, make_user(db, "alice").id)

    response = post_form(intruder_client, f"/listings/{listing.id}/delete")

    assert response.status_code == 403
    db.expire_all()
    assert db.get(Listing, listing.id) is not None


def test_other_user_cannot_edit_a_bundle(
    intruder_client: TestClient, db: Session
) -> None:
    bundle = make_bundle(db, make_user(db, "alice").id)

    response = post_form(intruder_client, f"/bundles/{bundle.id}/edit", BUNDLE_FORM)

    assert response.status_code == 403
    db.expire_all()
    assert db.get(Bundle, bundle.id).name == "Starter pack"


def test_other_user_cannot_delete_a_bundle(
    intruder_client: TestClient, db: Session
) -> None:
    bundle = make_bundle(db, make_user(db, "alice").id)

    response = post_form(intruder_client, f"/bundles/{bundle.id}/delete")

    assert response.status_code == 403
    db.expire_all()
    assert db.get(Bundle, bundle.id) is not None


def test_owner_can_delete_their_own_listing(client: TestClient, db: Session) -> None:
    # Control case: proves the 403s above come from ownership, not from a
    # request that would have failed for any user.
    alice = make_user(db, "alice")
    listing_id = make_listing(db, alice.id).id
    log_in_as(client, alice)

    response = post_form(client, f"/listings/{listing_id}/delete")

    assert response.status_code == 303
    db.expire_all()
    assert db.get(Listing, listing_id) is None
