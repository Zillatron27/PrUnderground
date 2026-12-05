"""
Encryption utilities for sensitive data storage.

Uses Fernet symmetric encryption with a key derived from SECRET_KEY.
"""

import hashlib
import logging
from base64 import urlsafe_b64encode
from cryptography.fernet import Fernet, InvalidToken

from .secret_config import require_secret

logger = logging.getLogger(__name__)

_fernet = None


class ApiKeyDecryptionError(Exception):
    """A stored API key could not be decrypted with the current SECRET_KEY."""


def get_encryption_key() -> bytes:
    """Derive a Fernet-compatible key from SECRET_KEY."""
    secret = require_secret("SECRET_KEY").encode()
    # Fernet requires a 32-byte key, base64-encoded
    key = hashlib.sha256(secret).digest()
    return urlsafe_b64encode(key)


def get_fernet() -> Fernet:
    """Get or create the Fernet instance."""
    global _fernet
    if _fernet is None:
        _fernet = Fernet(get_encryption_key())
    return _fernet


def encrypt_api_key(plaintext: str) -> str:
    """
    Encrypt an API key for storage.

    Args:
        plaintext: The API key to encrypt

    Returns:
        Encrypted string (base64-encoded)
    """
    if not plaintext:
        return plaintext
    return get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_api_key(ciphertext: str) -> str:
    """
    Decrypt an API key from storage.

    Raises ApiKeyDecryptionError if the stored value cannot be decrypted, which
    means SECRET_KEY has changed since the key was stored. The stored value is
    never returned as-is: it would be sent to FIO as if it were the API key.
    """
    if not ciphertext:
        return ciphertext
    try:
        return get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as error:
        logger.error("Stored API key could not be decrypted; SECRET_KEY may have changed")
        raise ApiKeyDecryptionError("Stored API key could not be decrypted") from error
