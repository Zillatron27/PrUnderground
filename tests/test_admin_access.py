"""The admin pages: only the configured admins reach them, and their output is escaped."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import log_in_as, make_user, post_form


@pytest.fixture(autouse=True)
def admin_is_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.admin.ADMIN_USERNAMES", ["root"])


def test_visitor_with_no_session_is_refused(client: TestClient) -> None:
    assert client.get("/admin/stats").status_code == 403


def test_logged_in_user_who_is_not_an_admin_is_refused(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "alice"))

    assert client.get("/admin/stats").status_code == 403


def test_admin_gets_the_stats_page(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "Root"))

    assert client.get("/admin/stats").status_code == 200


def test_cx_sync_error_text_is_escaped(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_in_as(client, make_user(db, "root"))

    async def failing_sync(db: Session) -> tuple[int, int]:
        raise RuntimeError("<img src=x onerror=alert(1)>")

    monkeypatch.setattr("app.services.cx_sync.sync_exchange_prices", failing_sync)

    response = post_form(client, "/admin/force-cx-sync")

    assert "&lt;img src=x onerror=alert(1)&gt;" in response.text
    assert "<img" not in response.text
