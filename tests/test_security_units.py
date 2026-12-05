"""Unit tests for the small security helpers: secrets, API-key storage, client IP."""

import pytest
from cryptography.fernet import Fernet
from starlette.requests import Request

from app.encryption import ApiKeyDecryptionError, decrypt_api_key, encrypt_api_key
from app.rate_limit import get_client_ip
from app.secret_config import (
    MINIMUM_SECRET_LENGTH,
    PLACEHOLDER_SECRETS,
    MissingSecretError,
    require_secret,
)

SECRET_NAME = "SOME_TEST_SECRET"


# --- Rule 12: secrets -------------------------------------------------------------


def test_missing_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SECRET_NAME, raising=False)
    with pytest.raises(MissingSecretError):
        require_secret(SECRET_NAME)


def test_empty_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SECRET_NAME, "")
    with pytest.raises(MissingSecretError):
        require_secret(SECRET_NAME)


@pytest.mark.parametrize("placeholder", sorted(PLACEHOLDER_SECRETS))
def test_env_example_placeholder_is_refused(
    monkeypatch: pytest.MonkeyPatch, placeholder: str
) -> None:
    monkeypatch.setenv(SECRET_NAME, placeholder)
    with pytest.raises(MissingSecretError):
        require_secret(SECRET_NAME)


def test_secret_one_character_too_short_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(SECRET_NAME, "a" * (MINIMUM_SECRET_LENGTH - 1))
    with pytest.raises(MissingSecretError):
        require_secret(SECRET_NAME)


def test_secret_of_minimum_length_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "a" * MINIMUM_SECRET_LENGTH
    monkeypatch.setenv(SECRET_NAME, secret)
    assert require_secret(SECRET_NAME) == secret


# --- Rule 13: stored API keys --------------------------------------------------------


def test_api_key_round_trips_through_encryption() -> None:
    stored = encrypt_api_key("my-fio-key")

    assert stored != "my-fio-key"
    assert decrypt_api_key(stored) == "my-fio-key"


def test_value_encrypted_under_another_key_raises_instead_of_being_returned() -> None:
    foreign = Fernet(Fernet.generate_key()).encrypt(b"my-fio-key").decode()

    with pytest.raises(ApiKeyDecryptionError):
        decrypt_api_key(foreign)


def test_unencrypted_legacy_value_raises_instead_of_being_returned() -> None:
    # Returning plaintext would send the stored value to FIO as if it were a key.
    with pytest.raises(ApiKeyDecryptionError):
        decrypt_api_key("plaintext-key-from-before-encryption")


# --- Rule 14: rate-limit identity ------------------------------------------------------


def make_request(headers: dict[str, str], client: tuple[str, int] | None) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/auth/connect",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": client,
        }
    )


def test_client_ip_uses_cloudflare_header_when_present() -> None:
    request = make_request({"CF-Connecting-IP": "203.0.113.7"}, ("10.0.0.2", 5555))
    assert get_client_ip(request) == "203.0.113.7"


def test_client_ip_ignores_client_supplied_x_forwarded_for() -> None:
    request = make_request({"X-Forwarded-For": "198.51.100.99"}, ("10.0.0.2", 5555))
    assert get_client_ip(request) == "10.0.0.2"


def test_client_ip_prefers_cloudflare_header_over_x_forwarded_for() -> None:
    request = make_request(
        {"X-Forwarded-For": "198.51.100.99", "CF-Connecting-IP": "203.0.113.7"},
        ("10.0.0.2", 5555),
    )
    assert get_client_ip(request) == "203.0.113.7"


def test_client_ip_falls_back_to_socket_address_without_header() -> None:
    request = make_request({}, ("192.0.2.10", 4444))
    assert get_client_ip(request) == "192.0.2.10"
