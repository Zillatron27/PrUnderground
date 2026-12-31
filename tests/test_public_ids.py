"""
A listing's public_id is what other tools store, so it must outlive a Replace
import and never move to another listing.
"""

from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Listing
from scripts.add_listing_public_id import main as migrate

from .conftest import add_listing, log_in_as, make_user
from .test_import import good_listing, listings_file, upload


def _ids(db: Session) -> dict[tuple[str, str | None], str]:
    db.expire_all()
    return {(listing.material_ticker, listing.location): listing.public_id for listing in db.query(Listing)}


def test_a_new_listing_never_inherits_a_deleted_ones_id(db: Session) -> None:
    user = make_user(db, "alice")
    first = add_listing(db, user)
    row_id, public_id = first.id, first.public_id
    db.delete(first)
    db.commit()

    second = add_listing(db, user)

    assert second.id == row_id  # SQLite reuses it, which is why public_id exists
    assert second.public_id != public_id


def test_replace_keeps_the_ids_of_the_same_listings(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user, material_ticker="RAT", location="Moria Station")
    add_listing(db, user, material_ticker="DW", location="Moria Station")
    before = _ids(db)
    log_in_as(client, user)

    response = upload(client, listings_file(
        good_listing("RAT", location="Moria Station", quantity=99),
        good_listing("DW", location="Hortus Station"),
    ), mode="replace")

    assert response.status_code == 200
    after = _ids(db)
    assert after[("RAT", "Moria Station")] == before[("RAT", "Moria Station")]
    assert after[("DW", "Hortus Station")] not in before.values()


def test_replace_does_not_guess_between_duplicates(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user, material_ticker="RAT", quantity=1)
    old = {listing.public_id for listing in db.query(Listing)}
    log_in_as(client, user)

    upload(client, listings_file(good_listing("RAT"), good_listing("RAT")), mode="replace")

    db.expire_all()
    new = {listing.public_id for listing in db.query(Listing)}
    assert len(new) == 2 and not new & old


def test_replace_never_takes_another_sellers_id(client: TestClient, db: Session) -> None:
    alice, bob = make_user(db, "alice"), make_user(db, "bob")
    bobs = add_listing(db, bob, material_ticker="RAT").public_id
    log_in_as(client, alice)

    upload(client, listings_file(good_listing("RAT")), mode="replace")

    db.expire_all()
    assert db.query(Listing).filter(Listing.user_id == alice.id).one().public_id != bobs


def test_migration_fills_in_old_listings_once(db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user)
    add_listing(db, user)
    # The table as 1.2.1 left it.
    db.execute(text("DROP INDEX ix_listings_public_id"))
    db.execute(text("ALTER TABLE listings DROP COLUMN public_id"))
    db.commit()
    # The script runs as its own process, so it never sees a pooled connection
    # that remembers the table as it was before.
    engine.dispose()

    migrate()
    first = db.execute(text("SELECT public_id FROM listings ORDER BY id")).scalars().all()
    db.commit()
    migrate()
    second = db.execute(text("SELECT public_id FROM listings ORDER BY id")).scalars().all()

    assert first == second
    assert len(set(first)) == 2 and all(first)
    index = next(i for i in inspect(engine).get_indexes("listings") if i["name"] == "ix_listings_public_id")
    assert index["unique"]
