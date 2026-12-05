"""
Rule R7: no silent FIO failures in the HTMX fragments.

The storage dropdowns, material suggestions and bundle inventory preview share
one helper that closes the FIO client, logs failures (username and exception
type, never the key), falls back to the last cached copy and says so, and
reads the same cache the dashboard sync fills.
"""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.fio_cache import fio_cache
from app.fio_client import FIOError
from app.models import User

from .conftest import FakeFIOState, fio_storage, get_csrf_token, log_in_as, make_user

API_KEY = "secret-api-key-123"
BASE = fio_storage("base-1", [("RAT", 30, "INVENTORY"), ("DW", 8, "BLOCKED")], name="Montem")


@pytest.fixture
def alice(client: TestClient, db: Session) -> User:
    user = make_user(db, "alice", api_key=API_KEY)
    log_in_as(client, user)
    return user


def preview_url(items: list[dict[str, object]]) -> str:
    return f"/bundles/api/inventory-preview?storage_id=base-1&items={json.dumps(items)}"


@pytest.mark.parametrize("url", ["/listings/api/storages", "/bundles/api/storages"])
def test_storage_dropdown_lists_fio_storages_and_closes_client(
    client: TestClient, alice: User, fake_fio: FakeFIOState, url: str
) -> None:
    fake_fio.storages["alice"] = [BASE]

    response = client.get(url)

    assert 'value="base-1"' in response.text
    assert "Montem" in response.text
    assert len(fake_fio.calls_named("close")) == 1


def test_failed_fetch_is_reported_logged_and_closes_client(
    client: TestClient, alice: User, fake_fio: FakeFIOState, caplog: pytest.LogCaptureFixture
) -> None:
    fake_fio.data_error = FIOError("FIO API error: 503")

    with caplog.at_level(logging.WARNING, logger="app.services.fio_lookup"):
        response = client.get("/listings/api/storages")

    assert response.status_code == 200
    assert "FIO could not be reached" in response.text
    assert len(fake_fio.calls_named("close")) == 1
    assert "alice" in caplog.text
    assert "FIOError" in caplog.text
    assert API_KEY not in caplog.text


def test_failed_fetch_falls_back_to_cached_storages_and_says_so(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [BASE]
    client.get("/listings/api/storages")
    fio_cache.expire_user("alice")
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get("/listings/api/storages")

    assert 'value="base-1"' in response.text
    assert "FIO unreachable: list from" in response.text
    assert len(fake_fio.calls_named("close")) == 2


def test_dashboard_sync_feeds_the_dropdown_cache(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [BASE]
    client.get("/api/dashboard/inventory")
    storage_fetches = len(fake_fio.calls_named("get_user_storage"))
    fake_fio.data_error = FIOError("would fail if called")

    response = client.get("/listings/api/storages")

    assert len(fake_fio.calls_named("get_user_storage")) == storage_fetches
    assert 'value="base-1"' in response.text
    assert "FIO unreachable" not in response.text


def test_manual_refresh_keeps_last_known_data_when_fio_fails(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [BASE]
    client.get("/listings/api/storages")
    fake_fio.data_error = FIOError("FIO API error: 503")

    client.post("/api/fio/refresh", data={"csrf_token": get_csrf_token(client)})
    response = client.get("/listings/api/storages")

    assert 'value="base-1"' in response.text
    assert "FIO unreachable: list from" in response.text


def test_unreadable_api_key_counts_as_fio_unreachable(
    client: TestClient, db: Session, fake_fio: FakeFIOState, caplog: pytest.LogCaptureFixture
) -> None:
    user = make_user(db, "alice")
    user.fio_api_key = "not-a-fernet-token"
    db.commit()
    log_in_as(client, user)

    with caplog.at_level(logging.WARNING, logger="app.services.fio_lookup"):
        response = client.get("/listings/api/storages")

    assert response.status_code == 200
    assert "FIO could not be reached" in response.text
    assert fake_fio.calls == []
    assert "alice" in caplog.text
    assert "not-a-fernet-token" not in caplog.text


def test_suggestions_fall_back_to_cache(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.production["alice"] = [{"Orders": [{"Outputs": [{"MaterialTicker": "RAT"}]}]}]
    assert 'value="RAT"' in client.get("/listings/api/suggestions").text
    fio_cache.expire_user("alice")
    fake_fio.data_error = FIOError("FIO API error: 503")

    datalist = client.get("/listings/api/suggestions").text
    dashboard = client.get("/api/dashboard/suggestions").text

    assert 'value="RAT"' in datalist
    assert "RAT" in dashboard
    assert "FIO could not be reached: production as of" in dashboard
    assert len(fake_fio.calls_named("close")) == 3


def test_inventory_preview_counts_inventory_only_and_closes_client(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [BASE]

    response = client.get(preview_url([{"ticker": "RAT", "qty": 10}, {"ticker": "DW", "qty": 1}]))

    assert "Can make 0 bundles" in response.text
    assert len(fake_fio.calls_named("close")) == 1


def test_inventory_preview_says_when_fio_is_unreachable(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get(preview_url([{"ticker": "RAT", "qty": 10}]))

    assert "FIO could not be reached" in response.text
    assert "Can make" not in response.text
    assert len(fake_fio.calls_named("close")) == 1


def test_inventory_preview_uses_stale_copy_and_says_so(
    client: TestClient, alice: User, fake_fio: FakeFIOState
) -> None:
    fake_fio.storages["alice"] = [BASE]
    client.get("/listings/api/storages")
    fio_cache.expire_user("alice")
    fake_fio.data_error = FIOError("FIO API error: 503")

    response = client.get(preview_url([{"ticker": "RAT", "qty": 10}]))

    assert "Can make 3 bundles" in response.text
    assert "FIO could not be reached: stock as of" in response.text
