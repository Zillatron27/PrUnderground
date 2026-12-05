"""Only the configured admins reach the admin pages."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import log_in_as, make_user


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
