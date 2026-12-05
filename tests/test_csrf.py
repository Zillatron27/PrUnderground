"""CSRF enforcement on every state-changing route."""

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.datastructures import UploadFile
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models import User

from .conftest import get_csrf_token, log_in_as, make_user

STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Routes deliberately exempt from the CSRF requirement. Adding to this list is
# a security decision: give the reason beside the entry.
CSRF_EXEMPT_ROUTES: dict[tuple[str, str], str] = {
    ("POST", "/auth/preview-discord-template"): (
        "Read-only preview of a template; it renders text and commits nothing."
    ),
}


@dataclass(frozen=True)
class StateChangingRoute:
    method: str
    path: str
    route: APIRoute

    @property
    def test_id(self) -> str:
        return f"{self.method} {self.path}"


def state_changing_routes() -> list[StateChangingRoute]:
    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods & STATE_CHANGING_METHODS):
            found.append(StateChangingRoute(method, route.path, route))
    return found


def request_without_csrf_token(
    browser: TestClient, target: StateChangingRoute
) -> Any:
    """
    Build a request that satisfies FastAPI's own form validation but carries
    no csrf_token, so only the CSRF check can be what rejects it.
    """
    url = target.path.replace("{listing_id}", "1").replace("{bundle_id}", "1")
    data: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for param in target.route.dependant.body_params:
        if param.name == "csrf_token":
            continue
        if param.field_info.annotation is UploadFile:
            files[param.name] = ("upload.json", b"{}")
        else:
            data[param.name] = "1"
    return browser.request(target.method, url, data=data, files=files or None)


@pytest.mark.parametrize(
    "target",
    [
        pytest.param(target, id=target.test_id)
        for target in state_changing_routes()
        if (target.method, target.path) not in CSRF_EXEMPT_ROUTES
    ],
)
def test_state_changing_route_requires_csrf_token(
    client: TestClient, db: Session, target: StateChangingRoute
) -> None:
    log_in_as(client, make_user(db, "alice"))

    response = request_without_csrf_token(client, target)

    assert response.status_code == 403
    # An admin or ownership check would also answer 403; only the CSRF check
    # says this, which proves the CSRF check ran first.
    assert "CSRF" in response.text


def test_exempt_routes_still_exist_so_the_allow_list_cannot_go_stale() -> None:
    existing = {(t.method, t.path) for t in state_changing_routes()}
    assert set(CSRF_EXEMPT_ROUTES) <= existing


def test_route_walk_finds_the_known_state_changing_routes() -> None:
    # Guards the walk itself: if route discovery broke, the parametrized test
    # above would silently check nothing.
    discovered = {(t.method, t.path) for t in state_changing_routes()}
    assert ("POST", "/auth/connect") in discovered
    assert ("POST", "/listings/{listing_id}/delete") in discovered
    assert len(discovered) >= 15


def test_valid_csrf_token_gets_past_the_check_on_fio_refresh(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_in_as(client, make_user(db, "alice"))
    sync_calls: list[str] = []

    async def stub_sync(user: User, db: Session, force: bool = False) -> bool:
        # The username is read now: once the request's session closes, the
        # User object is detached and its expired attributes cannot load.
        sync_calls.append(user.fio_username)
        return True

    monkeypatch.setattr("app.main.sync_user_fio_data", stub_sync)

    response = client.post(
        "/api/fio/refresh", data={"csrf_token": get_csrf_token(client)}
    )

    assert response.status_code == 200
    assert "FIO data updated" in response.text
    assert sync_calls == ["alice"]


def test_csrf_token_that_does_not_match_the_cookie_is_rejected(
    client: TestClient, db: Session
) -> None:
    log_in_as(client, make_user(db, "alice"))
    get_csrf_token(client)
    other_browser_token = get_csrf_token(TestClient(app))

    response = client.post("/api/fio/refresh", data={"csrf_token": other_browser_token})

    assert response.status_code == 403
