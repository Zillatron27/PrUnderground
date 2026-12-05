"""
Loading of the application's signing and encryption secrets.

Every secret is required in every environment. There are deliberately no
built-in defaults: a default secret is public knowledge, so anything signed or
encrypted with one can be forged or read by anyone who has seen this repo.
"""

import os

MINIMUM_SECRET_LENGTH = 32

# Values shipped in .env.example. Copying that file without editing it must not
# produce a working configuration.
PLACEHOLDER_SECRETS = frozenset(
    {
        "your-secret-key-here",
        "your-session-secret-here",
        "your-csrf-secret-here",
    }
)


class MissingSecretError(RuntimeError):
    """A required secret is absent, a placeholder, or too short to be safe."""


def require_secret(name: str) -> str:
    """Return the named secret from the environment, or refuse to start."""
    value = os.getenv(name, "")
    if not value:
        raise MissingSecretError(f"{name} is not set. See .env.example.")
    if value in PLACEHOLDER_SECRETS:
        raise MissingSecretError(f"{name} is still the .env.example placeholder.")
    if len(value) < MINIMUM_SECRET_LENGTH:
        raise MissingSecretError(
            f"{name} must be at least {MINIMUM_SECRET_LENGTH} characters."
        )
    return value
