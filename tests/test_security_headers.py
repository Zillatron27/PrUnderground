"""Response headers set on every response by the security_headers middleware."""

import pytest
from fastapi.testclient import TestClient

PATHS = ["/", "/listings/", "/auth/login", "/static/css/style.css", "/no-such-page"]


@pytest.mark.parametrize("path", PATHS)
def test_frame_ancestors_allows_only_this_site_and_apex(client: TestClient, path: str) -> None:
    policy = client.get(path).headers["Content-Security-Policy"]

    assert policy == (
        "frame-ancestors 'self' https://apex.prosperousuniverse.com "
        "https://www.prosperousuniverse.com"
    )


@pytest.mark.parametrize("path", PATHS)
def test_no_mime_sniffing(client: TestClient, path: str) -> None:
    assert client.get(path).headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("path", PATHS)
def test_referrer_policy_is_exactly_same_origin(client: TestClient, path: str) -> None:
    # Exactly same-origin, not something stricter: a form post inside the
    # embedded site reads its display flags (?embed=1) from the same-origin
    # Referer (app/display_flags.py). no-referrer would drop them and the
    # iframe would fall back to the full site after every form submit.
    assert client.get(path).headers["Referrer-Policy"] == "same-origin"
