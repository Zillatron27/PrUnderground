"""
The dashboard's FIO stock breakdown never shows a number it cannot know.

Only available = max(0, FIO stock - reserve) is stored. Above 0 the FIO stock
is available + reserve exactly; at 0 it could be anything up to the reserve.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import FakeFIOState, add_listing, fio_storage, log_in_as, make_user


@pytest.mark.parametrize(
    ("in_fio", "reserve", "expected", "unexpected"),
    [
        (30, 10, "(30 - 10)", "reserved)"),
        (3, 10, "(≤ 10 reserved)", "(10 - 10)"),
        (0, 0, "(0 - 0)", "reserved)"),
    ],
    ids=["above-reserve", "below-reserve", "empty-no-reserve"],
)
def test_breakdown_shows_only_known_stock(
    client: TestClient, db: Session, fake_fio: FakeFIOState,
    in_fio: int, reserve: int, expected: str, unexpected: str,
) -> None:
    user = make_user(db, "alice")
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", in_fio, "INVENTORY")])]
    add_listing(db, user, storage_id="base-1", storage_name="Montem", reserve_quantity=reserve)
    log_in_as(client, user)

    body = client.get("/api/dashboard/inventory").text

    assert expected in body
    assert unexpected not in body
