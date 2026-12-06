"""
The dashboard's Type cell shows one badge for an expired listing or bundle:
Expired, never the type beside it. A special one that has not expired keeps
its type badge and its expiry date. Both the page and the inventory rows it
reloads over HTMX render the cell the same way.
"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import ListingType

from .conftest import add_bundle, add_listing, log_in_as, make_user


def _type_cells(html: str) -> list[str]:
    return [cell.split("</td>", 1)[0] for cell in html.split('<td class="col-type">')[1:]]


def test_expired_shows_only_the_expired_badge(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    past = datetime.now() - timedelta(days=1)
    add_listing(db, user, listing_type=ListingType.SPECIAL, expires_at=past)
    add_bundle(db, user, listing_type=ListingType.SPECIAL, expires_at=past)
    log_in_as(client, user)

    page_cells = _type_cells(client.get("/dashboard").text)
    reloaded_cells = _type_cells(client.get("/api/dashboard/inventory").text)

    assert len(page_cells) == 2 and len(reloaded_cells) == 1
    for cell in page_cells + reloaded_cells:
        assert '<span class="badge badge-expired">Expired</span>' in cell
        assert "badge-special" not in cell
        assert "special" not in cell


def test_special_not_yet_expired_keeps_its_type_and_date(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    future = datetime.now() + timedelta(days=5)
    add_listing(db, user, listing_type=ListingType.SPECIAL, expires_at=future)
    add_bundle(db, user, listing_type=ListingType.SPECIAL, expires_at=future)
    log_in_as(client, user)

    page_cells = _type_cells(client.get("/dashboard").text)
    reloaded_cells = _type_cells(client.get("/api/dashboard/inventory").text)

    for cell in page_cells + reloaded_cells:
        assert '<span class="badge badge-special">special</span>' in cell
        assert f"expires {future.strftime('%d %b')}" in cell
        assert "Expired" not in cell
