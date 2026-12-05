"""
The Origin fallback of the CSRF check (a post with no CSRF cookie, as from
the game client's iframe) accepts the local dev server's origins only when
ENVIRONMENT is "development". Production does not set ENVIRONMENT.
"""

import pytest
from fastapi.testclient import TestClient

from app import csrf
from app.csrf import (
    DEVELOPMENT_EMBED_ORIGINS,
    PRODUCTION_EMBED_ORIGINS,
    embed_origins_for,
    generate_csrf_token,
)

from .conftest import new_client


@pytest.mark.parametrize("environment", [None, "", "production", "Development", "dev"])
def test_anything_but_development_allows_only_the_production_origins(
    environment: str | None,
) -> None:
    assert embed_origins_for(environment) == PRODUCTION_EMBED_ORIGINS


def test_development_adds_the_local_dev_server() -> None:
    origins = embed_origins_for("development")

    assert origins == PRODUCTION_EMBED_ORIGINS | DEVELOPMENT_EMBED_ORIGINS
    assert "http://localhost:8000" in origins
    assert "http://127.0.0.1:8000" in origins


def test_production_origins_are_not_local() -> None:
    assert not PRODUCTION_EMBED_ORIGINS & DEVELOPMENT_EMBED_ORIGINS
    assert all(origin.startswith("https://") for origin in PRODUCTION_EMBED_ORIGINS)


def test_the_test_suite_runs_with_production_origins() -> None:
    assert csrf.ALLOWED_EMBED_ORIGINS == PRODUCTION_EMBED_ORIGINS


def post_without_cookie(browser: TestClient, origin: str) -> int:
    """
    A theme update carrying a valid token but no CSRF cookie. Past the CSRF
    check the route answers 401 (nobody is logged in); the check itself
    answers 403.
    """
    assert "csrf_token" not in browser.cookies
    response = browser.post(
        "/auth/update-theme",
        data={"csrf_token": generate_csrf_token(), "tile_style": "lite"},
        headers={"Origin": origin},
    )
    return response.status_code


def test_production_origin_passes_the_cookieless_check() -> None:
    assert post_without_cookie(new_client(), "https://apex.prosperousuniverse.com") == 401


@pytest.mark.parametrize("origin", sorted(DEVELOPMENT_EMBED_ORIGINS))
def test_dev_origin_is_refused_outside_development(origin: str) -> None:
    assert post_without_cookie(new_client(), origin) == 403


@pytest.mark.parametrize("origin", sorted(DEVELOPMENT_EMBED_ORIGINS))
def test_dev_origin_passes_in_development(
    origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(csrf, "ALLOWED_EMBED_ORIGINS", embed_origins_for("development"))

    assert post_without_cookie(new_client(), origin) == 401
