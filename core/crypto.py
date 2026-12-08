"""Field-level encryption for secrets stored in the database (P0-S1).

Values are encrypted with Fernet (AES-128-CBC + HMAC-SHA256). Keys come from the
``NEURADESK_ENCRYPTION_KEY`` environment variable: ``.env`` locally, Secret
Manager → k8s Secret from Phase 2 (docs/INFRA.md §6). It may hold several
comma-separated keys for rotation: the first one encrypts, all of them decrypt
(``MultiFernet``). Generate a key with::

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

The environment is read on every call, like the SMTP settings, so tests and key
rotation need no restart hooks. Errors fail closed (never return undecryptable
data) and never include a key or a plaintext value in their message.

This module is generic: it knows nothing about which table or pack stores what.
"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

ENCRYPTION_KEY_ENV: str = "NEURADESK_ENCRYPTION_KEY"


class EncryptionKeyError(RuntimeError):
    """The encryption key is missing or malformed. The message never contains a key."""


class DecryptionError(ValueError):
    """A stored value cannot be decrypted with the configured keys (wrong key, tampered or plaintext)."""


def _raw_keys() -> list[str]:
    """Return the configured keys, in order, without empty entries."""
    return [k.strip() for k in os.getenv(ENCRYPTION_KEY_ENV, "").split(",") if k.strip()]


def is_key_configured() -> bool:
    """True when at least one encryption key is set (it is not validated here)."""
    return bool(_raw_keys())


def _fernet() -> MultiFernet:
    """Build the MultiFernet from the environment; raise EncryptionKeyError if unusable."""
    keys = _raw_keys()
    if not keys:
        raise EncryptionKeyError(
            f"{ENCRYPTION_KEY_ENV} is not set; it is required to read or write encrypted "
            "columns. Generate one with: python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\""
        )
    fernets: list[Fernet] = []
    for position, key in enumerate(keys, start=1):
        try:
            fernets.append(Fernet(key.encode()))
        except (ValueError, TypeError):
            # Deliberately no `from exc`: the original error may carry the key bytes.
            raise EncryptionKeyError(
                f"{ENCRYPTION_KEY_ENV} key #{position} is not a valid Fernet key "
                "(32 url-safe base64-encoded bytes)"
            ) from None
    return MultiFernet(fernets)


def encrypt(plaintext: str) -> str:
    """Encrypt ``plaintext`` with the first configured key and return the token as text."""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    """Decrypt a token made by :func:`encrypt` with any configured key.

    Raises DecryptionError for a wrong key, a modified token or a value that was
    never encrypted.
    """
    fernet = _fernet()
    try:
        return fernet.decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, UnicodeError):
        raise DecryptionError(
            f"stored value cannot be decrypted with {ENCRYPTION_KEY_ENV} "
            "(wrong key, modified value, or value that was never encrypted)"
        ) from None


def rotate(token: str) -> str:
    """Re-encrypt ``token`` with the first (newest) configured key."""
    fernet = _fernet()
    try:
        return fernet.rotate(token.encode("utf-8")).decode("ascii")
    except InvalidToken:
        raise DecryptionError(
            f"stored value cannot be decrypted with {ENCRYPTION_KEY_ENV} for rotation"
        ) from None
