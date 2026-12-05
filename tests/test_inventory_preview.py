"""The bundle inventory preview answers honestly when it cannot read its item list."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import FakeFIOState, fio_storage, log_in_as, make_user


def preview(client: TestClient, items: str) -> str:
    response = client.get(
        "/bundles/api/inventory-preview", params={"storage_id": "base-1", "items": items}
    )
    assert response.status_code == 200
    return response.text


@pytest.mark.parametrize(
    "items",
    [
        pytest.param("not json", id="not-json"),
        pytest.param("5", id="not-a-list"),
        pytest.param('{"ticker": "RAT", "qty": 1}', id="object-not-list"),
        pytest.param('["RAT"]', id="entry-not-object"),
        pytest.param('[{"ticker": "RAT", "qty": "two"}]', id="quantity-text"),
        pytest.param('[{"ticker": "RAT", "qty": 2.5}]', id="quantity-fraction"),
        pytest.param('[{"ticker": "RAT", "qty": null}]', id="quantity-null"),
        pytest.param('[{"ticker": "RAT", "qty": true}]', id="quantity-bool"),
        pytest.param('[{"ticker": 7, "qty": 1}]', id="ticker-not-text"),
    ],
)
def test_unreadable_item_list_says_so_without_asking_fio(
    client: TestClient, db: Session, fake_fio: FakeFIOState, items: str
) -> None:
    log_in_as(client, make_user(db, "alice"))

    text = preview(client, items)

    assert "Could not read the item list" in text
    assert fake_fio.calls == []


def test_readable_item_list_is_previewed(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    log_in_as(client, make_user(db, "alice"))
    fake_fio.storages["alice"] = [fio_storage("base-1", [("RAT", 10, "INVENTORY")])]

    text = preview(client, json.dumps([{"ticker": "rat", "qty": 2}, {"ticker": "DW"}]))

    assert "Could not read" not in text
    assert '<td class="ticker">RAT</td>' in text
    assert "Can make 0 bundles" in text
