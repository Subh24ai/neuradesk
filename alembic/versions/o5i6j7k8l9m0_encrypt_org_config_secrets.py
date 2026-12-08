"""Encrypt org_configs secrets at rest (P0-S1).

``smtp_user``, ``smtp_pass`` and ``slack_webhook_url`` become ``EncryptedString``
columns (``core/db_types.py``): stored as Fernet tokens in TEXT, because a token
is about 1.4x the plaintext plus ~100 characters and no longer fits
VARCHAR(255)/VARCHAR(500).

Upgrade: widen the columns to TEXT and encrypt every non-null value that is not
already a valid token for the configured key (so a database built by the app's
``create_all`` after P0-S1 is not encrypted twice). If any value must be
encrypted and ``NEURADESK_ENCRYPTION_KEY`` is missing, it stops *before* any
change with a clear error.

Downgrade: decrypt every value (the key is required when values exist), check
it fits the old width, narrow the columns back and store plaintext.

Revision ID: o5i6j7k8l9m0
Revises: n4h5i6j7k8l9
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from core.crypto import ENCRYPTION_KEY_ENV, DecryptionError, EncryptionKeyError, decrypt, encrypt

revision: str = "o5i6j7k8l9m0"
down_revision: str | Sequence[str] | None = "n4h5i6j7k8l9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Secret column → its VARCHAR length before this revision.
_SECRET_COLUMNS: dict[str, int] = {"smtp_user": 255, "smtp_pass": 255, "slack_webhook_url": 500}


def _stored_rows() -> list[dict[str, str | None]]:
    """Return org_id and every secret column for each org_configs row with a secret."""
    cols = ", ".join(_SECRET_COLUMNS)
    any_set = " OR ".join(f"{c} IS NOT NULL" for c in _SECRET_COLUMNS)
    result = op.get_bind().execute(
        sa.text(f"SELECT org_id, {cols} FROM org_configs WHERE {any_set}")
    )
    return [dict(row) for row in result.mappings()]


def _require_key(rows: list[dict[str, str | None]], action: str) -> None:
    """Raise a clear EncryptionKeyError if secrets are stored and no usable key is set."""
    if not rows:
        return
    try:
        encrypt("")
    except EncryptionKeyError as exc:
        raise EncryptionKeyError(
            f"org_configs holds secrets for {len(rows)} org(s); set {ENCRYPTION_KEY_ENV} "
            f"to {action} them. {exc}"
        ) from None


def _is_token(value: str) -> bool:
    """True if ``value`` already decrypts with the configured key."""
    try:
        decrypt(value)
    except DecryptionError:
        return False
    return True


def _write(rows: list[dict[str, str | None]]) -> None:
    """Store the secret columns of each row (values already transformed)."""
    if not rows:
        return
    sets = ", ".join(f"{c} = :{c}" for c in _SECRET_COLUMNS)
    stmt = sa.text(f"UPDATE org_configs SET {sets} WHERE org_id = :org_id")
    bind = op.get_bind()
    for row in rows:
        bind.execute(stmt, row)


def upgrade() -> None:
    """Widen the secret columns to TEXT and encrypt existing plaintext values."""
    rows = _stored_rows()
    _require_key(rows, "encrypt")
    encrypted = [
        {
            "org_id": row["org_id"],
            **{
                c: v if v is None or _is_token(v) else encrypt(v)
                for c in _SECRET_COLUMNS
                for v in [row[c]]
            },
        }
        for row in rows
    ]

    with op.batch_alter_table("org_configs") as batch:
        for column, length in _SECRET_COLUMNS.items():
            batch.alter_column(
                column, existing_type=sa.String(length=length), type_=sa.Text(),
                existing_nullable=True,
            )
    _write(encrypted)


def downgrade() -> None:
    """Decrypt the secret columns and narrow them back to their VARCHAR widths."""
    rows = _stored_rows()
    _require_key(rows, "decrypt")
    plaintext: list[dict[str, str | None]] = []
    for row in rows:
        out: dict[str, str | None] = {"org_id": row["org_id"]}
        for column, length in _SECRET_COLUMNS.items():
            value = row[column]
            if value is not None:
                value = decrypt(value)
                if len(value) > length:
                    raise ValueError(
                        f"org_configs.{column} for org {row['org_id']} is longer than "
                        f"{length} characters and cannot be downgraded"
                    )
            out[column] = value
        plaintext.append(out)

    with op.batch_alter_table("org_configs") as batch:
        for column, length in _SECRET_COLUMNS.items():
            batch.alter_column(
                column, existing_type=sa.Text(), type_=sa.String(length=length),
                existing_nullable=True,
            )
    _write(plaintext)
