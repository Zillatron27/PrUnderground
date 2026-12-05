"""Login and API-key handling through /auth/connect, /check-user and /refresh-key."""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.encryption import decrypt_api_key
from app.models import User

from .conftest import (
    FakeFIOState,
    get_csrf_token,
    log_in_as,
    make_user,
    post_form,
    session_cookie_set_by,
)


def connect(browser: TestClient, username: str, api_key: str) -> httpx.Response:
    return post_form(
        browser, "/auth/connect", {"fio_username": username, "fio_api_key": api_key}
    )


def user_count(db: Session) -> int:
    db.expire_all()
    return db.query(User).count()


def stored_key_ciphertext(db: Session, username: str) -> str:
    db.expire_all()
    user = db.query(User).filter(User.fio_username == username).one()
    assert user.fio_api_key is not None
    return user.fio_api_key


# --- Rule 1: login proves key ownership -------------------------------------


def test_key_owned_by_someone_else_cannot_log_in_to_existing_account(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    make_user(db, "victim", api_key="victims-real-key")
    original_ciphertext = stored_key_ciphertext(db, "victim")
    fake_fio.register_key("attackers-key", "attacker")

    response = connect(client, "victim", "attackers-key")

    assert response.status_code == 400
    assert not session_cookie_set_by(response)
    assert "session" not in client.cookies
    assert stored_key_ciphertext(db, "victim") == original_ciphertext
    assert user_count(db) == 1


def test_key_owned_by_someone_else_cannot_create_new_account(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.register_key("attackers-key", "attacker")

    response = connect(client, "brand_new_name", "attackers-key")

    assert response.status_code == 400
    assert not session_cookie_set_by(response)
    assert user_count(db) == 0


# --- Rule 2: successful login ------------------------------------------------


def test_login_with_own_key_creates_user_and_sets_session(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.register_key("alice-key", "alice")

    response = connect(client, "alice", "alice-key")

    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"
    assert session_cookie_set_by(response)
    assert user_count(db) == 1
    assert decrypt_api_key(stored_key_ciphertext(db, "alice")) == "alice-key"


def test_key_owner_comparison_ignores_case(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    fake_fio.register_key("alice-key", "ALICE")

    response = connect(client, "alice", "alice-key")

    assert response.status_code == 303
    assert session_cookie_set_by(response)
    assert user_count(db) == 1


def test_login_session_cookie_opens_the_dashboard(
    client: TestClient, fake_fio: FakeFIOState
) -> None:
    fake_fio.register_key("alice-key", "alice")
    connect(client, "alice", "alice-key")

    assert client.get("/dashboard").status_code == 200


def test_reconnecting_with_own_key_replaces_stored_key(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    make_user(db, "alice", api_key="old-key")
    fake_fio.register_key("new-key", "alice")

    response = connect(client, "alice", "new-key")

    assert response.status_code == 303
    assert decrypt_api_key(stored_key_ciphertext(db, "alice")) == "new-key"


# --- Rule 3: unrecognised key -------------------------------------------------


def test_key_fio_does_not_recognise_is_rejected(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    response = connect(client, "alice", "garbage-key")

    assert response.status_code == 400
    assert not session_cookie_set_by(response)
    assert user_count(db) == 0
    assert fake_fio.calls_named("get_key_owner") == [("get_key_owner", "garbage-key")]


# --- Rule 4: exact, case-insensitive username lookup ---------------------------


@pytest.mark.parametrize(
    "existing, typed",
    [("AXice", "A_ice"), ("Axyz", "A%"), ("Bob", "%")],
    ids=["underscore-is-not-a-wildcard", "percent-suffix-is-not-a-wildcard", "bare-percent"],
)
def test_username_wildcards_never_match_another_account(
    client: TestClient,
    db: Session,
    fake_fio: FakeFIOState,
    existing: str,
    typed: str,
) -> None:
    make_user(db, existing, api_key="existing-key")
    original_ciphertext = stored_key_ciphertext(db, existing)
    fake_fio.register_key("typed-key", typed)

    response = connect(client, typed, "typed-key")

    assert response.status_code == 303
    assert user_count(db) == 2
    assert stored_key_ciphertext(db, existing) == original_ciphertext
    assert decrypt_api_key(stored_key_ciphertext(db, typed)) == "typed-key"


def test_check_user_treats_underscore_literally(
    client: TestClient, db: Session
) -> None:
    make_user(db, "AXice")

    response = post_form(client, "/auth/check-user", {"fio_username": "A_ice"})

    assert response.status_code == 200
    # An existing account would not be offered the new-account wording.
    assert "AXice" not in response.text


def test_username_match_ignores_case(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    make_user(db, "Alice", api_key="old-key")
    fake_fio.register_key("new-key", "Alice")

    connect(client, "aLiCe", "new-key")

    assert user_count(db) == 1


# --- Rule 5: check-user never logs anyone in ------------------------------------


@pytest.mark.parametrize("account_exists", [True, False], ids=["existing", "unknown"])
def test_check_user_never_sets_a_session_cookie(
    client: TestClient, db: Session, account_exists: bool
) -> None:
    if account_exists:
        make_user(db, "alice")

    response = post_form(client, "/auth/check-user", {"fio_username": "alice"})

    assert response.status_code == 200
    assert not session_cookie_set_by(response)
    assert "session" not in client.cookies


# --- Rule 6: refresh-key ----------------------------------------------------------


def test_refresh_key_rejects_key_owned_by_another_user(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    user = make_user(db, "alice", api_key="alice-old-key")
    original_ciphertext = stored_key_ciphertext(db, "alice")
    log_in_as(client, user)
    fake_fio.register_key("bobs-key", "bob")

    response = post_form(client, "/auth/refresh-key", {"fio_api_key": "bobs-key"})

    assert response.status_code == 400
    assert stored_key_ciphertext(db, "alice") == original_ciphertext


def test_refresh_key_accepts_the_users_own_key(
    client: TestClient, db: Session, fake_fio: FakeFIOState
) -> None:
    user = make_user(db, "alice", api_key="alice-old-key")
    log_in_as(client, user)
    fake_fio.register_key("alice-new-key", "alice")

    response = post_form(client, "/auth/refresh-key", {"fio_api_key": "alice-new-key"})

    assert response.status_code == 303
    assert decrypt_api_key(stored_key_ciphertext(db, "alice")) == "alice-new-key"


def test_login_page_hands_out_a_csrf_token(client: TestClient) -> None:
    assert get_csrf_token(client)
