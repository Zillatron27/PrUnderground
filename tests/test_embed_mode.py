"""
Embed mode (?embed=1 and the other display flags) survives redirects and form posts.

Inside the game client's iframe the flags exist only in the URL. A redirect or
a page rendered in answer to a POST that drops them brings back the full site.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.datastructures import UploadFile
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app

from .conftest import (
    FakeFIOState,
    add_bundle,
    add_listing,
    get_csrf_token,
    log_in_as,
    make_user,
)

EMBED_PAGE = "http://testserver/dashboard?embed=1"
NO_CHROME_CLASS = "no-chrome"


@dataclass(frozen=True)
class RouteCall:
    method: str
    path: str
    route: APIRoute

    @property
    def test_id(self) -> str:
        return f"{self.method} {self.path}"


def all_route_calls() -> list[RouteCall]:
    calls = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods - {"HEAD"}):
            calls.append(RouteCall(method, route.path, route))
    return calls


def concrete_path(path: str) -> str:
    return (
        path.replace("{listing_id}", "1")
        .replace("{bundle_id}", "1")
        .replace("{username}", "alice")
    )


# Values for form fields whose "1" would fail validation before the handler
# could reach its redirect. Keyed by field name, so no route is listed here.
FORM_VALUE_OVERRIDES = {
    "price_type": "contact_me",
    "listing_type": "standing",
    "stock_mode": "manual",
    "material_ticker": "RAT",
    "currency": "AIC",
    "mode": "merge_update",
    "cx_offset_type": "percent",
    "expires_at": "",
}


def send_from_embedded_page(
    browser: TestClient, call: RouteCall, extra_headers: dict[str, str] | None = None
) -> httpx.Response:
    """
    Make the request the way it would come from a page opened with ?embed=1:
    a GET carries the flag in its own URL, a POST in its Referer.
    """
    url = concrete_path(call.path)
    headers = {"referer": EMBED_PAGE, **(extra_headers or {})}
    if call.method == "GET":
        return browser.get(url, params={"embed": "1"}, headers=headers)

    data: dict[str, str] = {"csrf_token": get_csrf_token(browser), "item_ticker_0": "RAT"}
    files: dict[str, tuple[str, bytes]] = {}
    for param in call.route.dependant.body_params:
        if param.name == "csrf_token":
            continue
        if param.field_info.annotation is UploadFile:
            files[param.name] = ("upload.json", b"{}")
        else:
            data[param.name] = FORM_VALUE_OVERRIDES.get(param.name, "1")
    return browser.request(call.method, url, data=data, files=files or None, headers=headers)


def location_flags(response: httpx.Response) -> dict[str, list[str]]:
    return parse_qs(urlsplit(response.headers["location"]).query)


def redirects_seen(browser: TestClient) -> dict[str, httpx.Response]:
    seen = {}
    for call in all_route_calls():
        response = send_from_embedded_page(browser, call)
        if response.is_redirect:
            seen[call.test_id] = response
    return seen


# --- Every redirect in the app keeps the flags -------------------------------


def test_every_redirect_for_a_logged_out_visitor_keeps_embed(
    client: TestClient, fake_fio: FakeFIOState
) -> None:
    seen = redirects_seen(client)

    for route, response in seen.items():
        assert location_flags(response).get("embed") == ["1"], route
    # Guards the walk: every page or form behind a login sends a logged-out
    # visitor to the login page, so these at least must have redirected.
    assert {
        "GET /dashboard",
        "GET /listings/new",
        "POST /listings/new",
        "POST /bundles/{bundle_id}/edit",
        "GET /auth/account",
        "POST /auth/update-contact",
    } <= set(seen)


def test_every_redirect_for_a_logged_in_user_keeps_embed(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    # Named "1" so the walk's placeholder form values (fio_username=1,
    # fio_api_key=1) are a valid login and key refresh for this account.
    user = make_user(db, "1")
    fake_fio.register_key("1", "1")
    add_listing(db, user)
    add_bundle(db, user)
    log_in_as(client, user)

    seen = redirects_seen(client)

    for route, response in seen.items():
        assert location_flags(response).get("embed") == ["1"], route
    # The redirect after each kind of successful form post. Logout runs once
    # the walk reaches it, so routes after it are covered by the test above.
    assert {
        "POST /auth/connect",
        "POST /auth/refresh-key",
        "POST /auth/update-contact",
        "POST /auth/update-discord-template",
        "POST /listings/new",
        "POST /bundles/new",
        "POST /auth/logout",
    } <= set(seen)


def test_redirect_keeps_the_target_urls_own_query(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "alice"))

    response = client.post(
        "/auth/update-contact",
        data={"csrf_token": get_csrf_token(client)},
        headers={"referer": EMBED_PAGE},
    )

    assert response.status_code == 303
    assert location_flags(response) == {"contact_updated": ["1"], "embed": ["1"]}


# --- The login flow stays embedded end to end --------------------------------


def form_action(html: str, path: str) -> str:
    match = re.search(rf'<form action="({re.escape(path)}[^"]*)" method="post"', html)
    assert match, f"no form posting to {path}"
    return match.group(1).replace("&amp;", "&")


def test_login_flow_keeps_embed_mode_end_to_end(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.register_key("alices-key", "alice")

    login_page = client.get("/auth/login?embed=1")
    assert NO_CHROME_CLASS in login_page.text
    token = get_csrf_token(client)

    # Each step posts to the action its page rendered, from that page.
    check_user_action = form_action(login_page.text, "/auth/check-user")
    step_two = client.post(
        check_user_action,
        data={"fio_username": "alice", "csrf_token": token},
        headers={"referer": "http://testserver/auth/login?embed=1"},
    )
    assert step_two.status_code == 200
    assert NO_CHROME_CLASS in step_two.text.split(">", 2)[1], "step 2 page lost embed mode"

    connect_action = form_action(step_two.text, "/auth/connect")
    connected = client.post(
        connect_action,
        data={"fio_username": "alice", "fio_api_key": "alices-key", "csrf_token": token},
        headers={"referer": f"http://testserver{check_user_action}"},
    )
    assert connected.status_code == 303
    assert connected.headers["location"] == "/dashboard?embed=1"


def test_page_rendered_from_a_post_reads_embed_from_the_referer(client: TestClient) -> None:
    response = client.post(
        "/auth/check-user",
        data={"fio_username": "alice", "csrf_token": get_csrf_token(client)},
        headers={"referer": "http://testserver/auth/login?embed=1"},
    )

    assert NO_CHROME_CLASS in response.text.split(">", 2)[1]
    assert form_action(response.text, "/auth/connect") == "/auth/connect?embed=1"


# --- The Referer can only ever set the display flags -------------------------


def logout_from(browser: TestClient, referer: str) -> httpx.Response:
    return browser.post(
        "/auth/logout", data={"csrf_token": get_csrf_token(browser)}, headers={"referer": referer}
    )


def test_referer_from_another_host_is_ignored(client: TestClient) -> None:
    response = logout_from(client, "https://elsewhere.example/dashboard?embed=1")

    assert response.headers["location"] == "/"


def test_unknown_parameters_and_values_in_the_referer_are_dropped(client: TestClient) -> None:
    referer = (
        "http://testserver/dashboard?embed=2&narrow=yes&chrome=0"
        "&next=https://elsewhere.example/&theme=x"
    )

    response = logout_from(client, referer)

    assert response.headers["location"] == "/?chrome=0"


def test_non_embed_session_is_unchanged(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "alice"))

    dashboard = client.get("/dashboard")
    response = logout_from(client, "http://testserver/dashboard")

    assert NO_CHROME_CLASS not in dashboard.text.split(">", 2)[1]
    assert response.headers["location"] == "/"
    assert client.get("/dashboard").headers["location"] == "/auth/login"
