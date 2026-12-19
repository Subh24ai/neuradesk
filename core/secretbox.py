"""Encryption for secrets that organisations store in NeuraDesk (API passwords, webhooks).

The key comes from ``SETTINGS_ENCRYPTION_KEY``, or from ``API_SECRET_KEY`` when that is
unset. Changing the key makes stored values unreadable; admins then re-enter them.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = "enc:v1:"


class SecretUnreadableError(RuntimeError):
    """A stored secret can't be decrypted (the encryption key changed)."""


def _fernet() -> Fernet:
    """Build the cipher from the configured key (read per call, so .env is honoured)."""
    key = (
        os.environ.get("SETTINGS_ENCRYPTION_KEY")
        or os.environ.get("API_SECRET_KEY")
        or "dev-insecure-key-change-me"  # api.auth refuses to start without a key in production
    )
    digest = hashlib.sha256(b"neuradesk-org-settings:" + key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    """Encrypt ``value`` for storage."""
    return _PREFIX + _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(stored: str) -> str:
    """Return the original value. Text saved before encryption existed is returned as is."""
    if not stored.startswith(_PREFIX):
        return stored
    try:
        return _fernet().decrypt(stored[len(_PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretUnreadableError(
            "A stored organisation secret can't be decrypted; re-enter it in Admin → Settings"
        ) from exc
