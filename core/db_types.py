"""Generic SQLAlchemy column types for the shared core.

``EncryptedString`` stores a secret encrypted at rest (``core/crypto.py``) and
hands plaintext to the ORM. Use it for any credential a tenant configures:
SMTP and Slack today, ServiceNow and other per-org integrations later. Such
columns are write-only from the API's point of view: never put them in a
response model (``tests/test_secrets_not_exposed.py`` enforces this).

Nothing here knows which table or pack uses the type.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Column, Engine, MetaData, Text, inspect, select, type_coerce
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

from core.crypto import ENCRYPTION_KEY_ENV, DecryptionError, EncryptionKeyError, decrypt, encrypt


class EncryptedString(TypeDecorator[str]):
    """A string column stored as a Fernet token (TEXT); plaintext in Python.

    ``None`` is stored as NULL. Writing without a key raises EncryptionKeyError;
    reading with a wrong key raises DecryptionError. Neither ever returns or
    stores plaintext silently.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        """Encrypt the value on its way into the database."""
        return None if value is None else encrypt(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        """Decrypt the value on its way out of the database."""
        return None if value is None else decrypt(value)

    def copy(self, **kw: Any) -> EncryptedString:
        """Return a copy of this type (keeps Alembic/SQLAlchemy copies encrypted)."""
        return EncryptedString()


def encrypted_columns(metadata: MetaData) -> list[Column[Any]]:
    """Return every column in ``metadata`` that uses EncryptedString, in table order."""
    return [
        column
        for table in metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, EncryptedString)
    ]


def verify_encrypted_columns(engine: Engine, metadata: MetaData) -> None:
    """Fail fast at startup if stored secrets cannot be read with the configured key.

    No stored secrets → passes without a key. Stored secrets and no key →
    EncryptionKeyError. Any stored value the key cannot decrypt (wrong key, or
    plaintext left by a skipped migration) → DecryptionError naming the column.
    Values and keys are never included in the error or logged.
    """
    insp = inspect(engine)
    with engine.connect() as conn:
        for column in encrypted_columns(metadata):
            table = column.table
            if not insp.has_table(table.name):
                continue
            where = f"{table.name}.{column.name}"
            raw = type_coerce(column, Text())  # read the stored token, skip auto-decrypt
            values = conn.execute(select(raw).where(column.is_not(None))).scalars().all()
            if not values:
                continue
            _require_key(where)
            for value in values:
                try:
                    decrypt(value)
                except DecryptionError:
                    raise DecryptionError(
                        f"{where} holds a value that {ENCRYPTION_KEY_ENV} cannot decrypt: "
                        "wrong key, or plaintext left behind (run python -m scripts.migrate_db)"
                    ) from None


def _require_key(where: str) -> None:
    """Raise EncryptionKeyError naming ``where`` if no usable key is configured."""
    try:
        encrypt("")
    except EncryptionKeyError as exc:
        raise EncryptionKeyError(f"encrypted values are stored in {where}, but {exc}") from None
