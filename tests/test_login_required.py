"""A request that needs a login and has none is sent to the login page, HTMX or not."""

from fastapi.testclient import TestClient

from .conftest import FakeFIOState
from .test_embed_mode import all_route_calls, send_from_embedded_page

HTMX_HEADERS = {"HX-Request": "true"}


def test_page_load_without_a_session_gets_a_303_to_login(client: TestClient) -> None:
    response = client.get("/dashboard?embed=1")

    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?embed=1"


def test_htmx_request_without_a_session_gets_hx_redirect_not_the_login_page(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/dashboard/inventory",
        headers={**HTMX_HEADERS, "referer": "http://testserver/dashboard?embed=1"},
    )

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["hx-redirect"] == "/auth/login?embed=1"
    assert "location" not in response.headers


def test_htmx_request_from_a_normal_page_redirects_to_plain_login(client: TestClient) -> None:
    response = client.get(
        "/api/dashboard/status",
        headers={**HTMX_HEADERS, "referer": "http://testserver/dashboard"},
    )

    assert response.status_code == 204
    assert response.headers["hx-redirect"] == "/auth/login"


def test_no_login_check_answers_an_htmx_request_with_a_redirect(
    client: TestClient, fake_fio: FakeFIOState
) -> None:
    hx_redirected = set()
    for call in all_route_calls():
        response = send_from_embedded_page(client, call, extra_headers=HTMX_HEADERS)

        if response.is_redirect:
            assert not response.headers["location"].startswith("/auth/login"), call.test_id
        if "hx-redirect" in response.headers:
            assert response.status_code == 204, call.test_id
            assert response.headers["hx-redirect"] == "/auth/login?embed=1", call.test_id
            hx_redirected.add(call.test_id)

    # Both kinds of login check: require_user and the hand-written ones.
    assert {
        "GET /api/dashboard/inventory",
        "GET /listings/api/storages",
        "POST /listings/new",
        "POST /auth/refresh-key",
    } <= hx_redirected
