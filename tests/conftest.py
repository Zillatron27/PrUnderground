"""
Shared test setup.

The environment variables are set at the top of this module, before anything
imports `app`, because the app reads its secrets and DATABASE_URL at import
time and refuses to start without them.
"""

import os
import re
import socket
import tempfile
from pathlib import Path
from typing import Any, Iterator

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# app.main mounts StaticFiles with a path relative to the working directory.
os.chdir(REPO_ROOT)

# Throwaway SQLite file rather than ":memory:": every connection to an
# in-memory database is a separate database unless a StaticPool is forced
# onto an engine the app creates itself, whereas a file is shared by all
# connections with no change to app code. The directory is deleted on exit.
_DATABASE_DIRECTORY = tempfile.TemporaryDirectory(prefix="prunderground-tests-")

TEST_SECRET_KEY = "test-secret-key-0123456789abcdef0123456789abcdef"
TEST_SESSION_SECRET = "test-session-secret-0123456789abcdef0123456789"
TEST_CSRF_SECRET = "test-csrf-secret-0123456789abcdef0123456789abc"

# Plain assignment (not setdefault) so a developer's shell or .env can never
# leak real secrets or the real database into a test run.
os.environ["SECRET_KEY"] = TEST_SECRET_KEY
os.environ["SESSION_SECRET"] = TEST_SESSION_SECRET
os.environ["CSRF_SECRET"] = TEST_CSRF_SECRET
os.environ["DATABASE_URL"] = f"sqlite:///{_DATABASE_DIRECTORY.name}/test.db"
# load_dotenv() does not override existing variables, so setting these
# here keeps the repo's .env out of the tests.
os.environ["ADMIN_USERNAMES"] = ""
# Production behaviour, so a developer's ENVIRONMENT=development (shell or
# .env) cannot widen what the tests accept.
os.environ["ENVIRONMENT"] = "production"
os.environ["FIO_API_BASE"] = "http://fio.invalid"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.encryption import encrypt_api_key  # noqa: E402
from app.fio_cache import fio_cache  # noqa: E402
from app.fio_client import FIOAuthError  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Bundle, BundleItem, Listing, PriceType, User  # noqa: E402
from app.rate_limit import limiter  # noqa: E402
from app.routers.auth import sign_session  # noqa: E402


class FakeFIOState:
    """
    Configuration and call log shared by every FakeFIOClient in one test.

    key_owners maps an API key to the FIO username FIO would say it belongs
    to. A key that is not registered is one FIO does not recognise.
    """

    def __init__(self) -> None:
        self.key_owners: dict[str, str] = {}
        self.user_infos: dict[str, dict[str, Any] | None] = {}
        self.calls: list[tuple[str, ...]] = []
        # Per-username data the user data endpoints return (default: none).
        self.storages: dict[str, list[dict[str, Any]]] = {}
        self.sites: dict[str, list[dict[str, Any]]] = {}
        self.warehouses: dict[str, list[dict[str, Any]]] = {}
        self.production: dict[str, list[dict[str, Any]]] = {}
        # When set, every user data endpoint raises this, as an unreachable
        # or failing FIO would.
        self.data_error: Exception | None = None
        # The public game data endpoints: what they return, or what they raise.
        self.materials: list[dict[str, Any]] = []
        self.planets: list[dict[str, Any]] = []
        self.materials_error: Exception | None = None
        self.planets_error: Exception | None = None

    def register_key(self, api_key: str, owner: str) -> None:
        self.key_owners[api_key] = owner

    def calls_named(self, name: str) -> list[tuple[str, ...]]:
        return [call for call in self.calls if call[0] == name]


class FakeFIOClient:
    """Stands in for app.fio_client.FIOClient without any network access."""

    def __init__(self, state: FakeFIOState, api_key: str | None) -> None:
        self._state = state
        self.api_key = api_key

    async def get_key_owner(self) -> str:
        self._state.calls.append(("get_key_owner", str(self.api_key)))
        if self.api_key not in self._state.key_owners:
            raise FIOAuthError("Authentication failed - check API key")
        return self._state.key_owners[self.api_key]

    async def get_user_info(self, username: str) -> dict[str, Any] | None:
        self._state.calls.append(("get_user_info", username))
        return self._state.user_infos.get(
            username, {"CompanyCode": "TEST", "CompanyName": "Test Co"}
        )

    def _user_data(
        self, name: str, username: str, source: dict[str, list[dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        self._state.calls.append((name, username))
        if self._state.data_error is not None:
            raise self._state.data_error
        return source.get(username, [])

    async def get_user_storage(self, username: str) -> list[dict[str, Any]]:
        return self._user_data("get_user_storage", username, self._state.storages)

    async def get_user_sites(self, username: str) -> list[dict[str, Any]]:
        return self._user_data("get_user_sites", username, self._state.sites)

    async def get_user_warehouses(self, username: str) -> list[dict[str, Any]]:
        return self._user_data("get_user_warehouses", username, self._state.warehouses)

    async def get_user_production(self, username: str) -> list[dict[str, Any]]:
        return self._user_data("get_user_production", username, self._state.production)

    async def get_all_materials(self) -> list[dict[str, Any]]:
        self._state.calls.append(("get_all_materials",))
        if self._state.materials_error is not None:
            raise self._state.materials_error
        return self._state.materials

    async def get_all_planets(self) -> list[dict[str, Any]]:
        self._state.calls.append(("get_all_planets",))
        if self._state.planets_error is not None:
            raise self._state.planets_error
        return self._state.planets

    async def close(self) -> None:
        self._state.calls.append(("close",))


def fio_storage(
    addressable_id: str,
    items: list[tuple[str, int, str]],
    storage_type: str = "STORE",
    name: str | None = None,
) -> dict[str, Any]:
    """A /storage/{username} entry with (ticker, amount, item Type) items."""
    return {
        "AddressableId": addressable_id,
        "StorageId": f"storage-of-{addressable_id}",
        "Name": name,
        "Type": storage_type,
        "StorageItems": [
            {"MaterialTicker": ticker, "MaterialAmount": amount, "Type": item_type}
            for ticker, amount, item_type in items
        ],
    }


@pytest.fixture(autouse=True)
def block_outbound_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Fail loudly if any test (or the app) tries to reach the network.

    Only the async client is blocked: the app talks to FIO through
    httpx.AsyncClient, while the sync httpx.Client is what TestClient is
    built on and must keep working. The socket guard catches anything else.
    """

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("A test attempted a network call")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "request", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def clean_database() -> Iterator[None]:
    """Give every test an empty database."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> None:
    """The 10/minute auth limits would otherwise trip across tests."""
    limiter.reset()


@pytest.fixture
def fake_fio(monkeypatch: pytest.MonkeyPatch) -> FakeFIOState:
    """Replace FIOClient everywhere the app instantiates it."""
    state = FakeFIOState()

    def build_client(api_key: str | None = None) -> FakeFIOClient:
        return FakeFIOClient(state, api_key)

    # Each module imports the class by name, so each binding is patched.
    monkeypatch.setattr("app.routers.auth.FIOClient", build_client)
    monkeypatch.setattr("app.services.fio_sync.FIOClient", build_client)
    monkeypatch.setattr("app.services.fio_lookup.FIOClient", build_client)
    monkeypatch.setattr("app.services.material_sync.FIOClient", build_client)
    monkeypatch.setattr("app.services.planet_sync.FIOClient", build_client)
    return state


@pytest.fixture(autouse=True)
def empty_fio_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """The FIO cache is a process-wide object; give every test an empty one."""
    monkeypatch.setattr(fio_cache, "_cache", {})


def new_client() -> TestClient:
    """
    A browser-like client. Used without `with`, so Starlette never runs the
    app's lifespan: no startup FIO sync and no background scheduler.
    Redirects are not followed so tests can see them.
    """
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def client() -> TestClient:
    return new_client()


@pytest.fixture
def db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def make_user(db: Session, username: str, api_key: str = "stored-key") -> User:
    """Insert a user whose stored FIO key is encrypted the way the app does."""
    user = User(fio_username=username, fio_api_key=encrypt_api_key(api_key))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def add_listing(db: Session, user: User, **fields: Any) -> Listing:
    """Insert a listing for `user`; any column can be given as a keyword."""
    values: dict[str, Any] = {"material_ticker": "RAT", "price_type": PriceType.CONTACT_ME}
    values.update(fields)
    listing = Listing(user_id=user.id, **values)
    db.add(listing)
    db.commit()
    db.refresh(listing)
    return listing


def add_bundle(
    db: Session, user: User, items: list[tuple[str, int]] | None = None, **fields: Any
) -> Bundle:
    """Insert a bundle for `user` with (ticker, quantity) items, default one RAT."""
    values: dict[str, Any] = {"name": "Starter pack"}
    values.update(fields)
    bundle = Bundle(user_id=user.id, **values)
    bundle.items = [
        BundleItem(material_ticker=ticker, quantity=quantity)
        for ticker, quantity in (items or [("RAT", 1)])
    ]
    db.add(bundle)
    db.commit()
    db.refresh(bundle)
    return bundle


def table_body(html: str) -> str:
    """The listing/bundle rows only, so page chrome cannot satisfy an assertion."""
    return html.split("<tbody", 1)[1].split("</tbody>", 1)[0]


def listing_order(html: str, tickers: list[str]) -> list[str]:
    """The given tickers in the order their rows appear on a listings page."""
    body = table_body(html)
    return sorted(tickers, key=lambda ticker: body.index(f'data-copy="{ticker}"'))


def log_in_as(browser: TestClient, user: User) -> str:
    """Give `browser` a valid session cookie for `user`; return the token."""
    token = sign_session(user)
    browser.cookies.set("session", token)
    return token


CSRF_META_PATTERN = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


def get_csrf_token(browser: TestClient) -> str:
    """
    Obtain a token the way a browser does: load a page, which sets the
    csrf_token cookie and embeds the matching token in the page.
    """
    response = browser.get("/auth/login")
    match = CSRF_META_PATTERN.search(response.text)
    assert match, "login page did not embed a CSRF token"
    return match.group(1)


def post_form(
    browser: TestClient, url: str, data: dict[str, str] | None = None, **kwargs: Any
) -> httpx.Response:
    """POST a form with a valid CSRF token, as the app's own forms do."""
    form = dict(data or {})
    form["csrf_token"] = get_csrf_token(browser)
    return browser.post(url, data=form, **kwargs)


def session_cookie_set_by(response: httpx.Response) -> bool:
    """True if the response asked the browser to store a non-empty session."""
    for header in response.headers.get_list("set-cookie"):
        if header.startswith("session=") and not header.startswith('session=""'):
            return True
    return False

