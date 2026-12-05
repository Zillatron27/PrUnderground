"""Session cookies: revocation, tampering and logout."""

from typing import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app.routers.auth import sign_session

from .conftest import TEST_SESSION_SECRET, log_in_as, make_user, new_client, post_form


def is_redirected_to_login(response: httpx.Response) -> bool:
    return response.status_code == 303 and response.headers["location"] == "/auth/login"


# --- Rule 9: sessions are revocable ---------------------------------------------


def test_old_session_cookie_is_dead_after_logout(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    old_token = log_in_as(client, user)
    assert client.get("/dashboard").status_code == 200

    post_form(client, "/auth/logout")

    replaying_browser = new_client()
    replaying_browser.cookies.set("session", old_token)
    assert is_redirected_to_login(replaying_browser.get("/dashboard"))
    assert is_redirected_to_login(client.get("/dashboard"))


def test_logout_revokes_the_session_on_other_devices(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    other_device_token = sign_session(user)
    log_in_as(client, user)

    post_form(client, "/auth/logout")

    other_device = new_client()
    other_device.cookies.set("session", other_device_token)
    assert is_redirected_to_login(other_device.get("/auth/account"))


def test_token_stops_working_once_session_version_moves_on(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    log_in_as(client, user)
    assert client.get("/auth/account").status_code == 200

    user.session_version += 1
    db.commit()

    assert is_redirected_to_login(client.get("/auth/account"))


def test_token_for_one_user_never_authenticates_as_another(
    client: TestClient, db: Session
) -> None:
    alice = make_user(db, "alice")
    make_user(db, "bob")
    log_in_as(client, alice)

    response = client.get("/auth/account")

    assert response.status_code == 200
    assert "alice" in response.text
    assert "bob" not in response.text


# --- Rule 10: forged or damaged cookies ---------------------------------------------


def valid_token_for(db: Session) -> str:
    return sign_session(make_user(db, "alice"))


@pytest.mark.parametrize(
    "tamper",
    [
        lambda token: token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB"),
        lambda token: "x" + token,
        lambda token: token.split(".")[0],
        lambda token: "",
        lambda token: "not-a-session-at-all",
    ],
    ids=["altered-signature", "prefixed", "truncated", "empty", "garbage"],
)
def test_tampered_or_garbage_session_cookie_does_not_authenticate(
    client: TestClient, db: Session, tamper: Callable[[str], str]
) -> None:
    client.cookies.set("session", tamper(valid_token_for(db)))

    assert is_redirected_to_login(client.get("/auth/account"))


def test_session_signed_with_a_different_secret_does_not_authenticate(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    attacker_serializer = URLSafeTimedSerializer(
        "attacker-chosen-secret-0123456789abcdef", salt="session"
    )
    forged = attacker_serializer.dumps(
        {"user_id": user.id, "session_version": user.session_version}
    )
    client.cookies.set("session", forged)

    assert is_redirected_to_login(client.get("/auth/account"))


def test_session_signed_with_the_right_secret_but_wrong_salt_does_not_authenticate(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    other_purpose = URLSafeTimedSerializer(TEST_SESSION_SECRET, salt="csrf")
    client.cookies.set(
        "session",
        other_purpose.dumps({"user_id": user.id, "session_version": user.session_version}),
    )

    assert is_redirected_to_login(client.get("/auth/account"))


# --- Rule 11: logout requires POST -----------------------------------------------------


def test_get_logout_is_not_allowed_and_keeps_the_session(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    log_in_as(client, user)

    response = client.get("/auth/logout")

    assert response.status_code == 405
    assert client.get("/auth/account").status_code == 200
