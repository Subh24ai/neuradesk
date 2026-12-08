"""Drop the redundant invites_code_key unique constraint (Postgres).

Revision c3d4e5f6a7b8 declared ``invites.code`` with ``unique=True`` *and*
created the unique index ``ix_invites_code``. On Postgres that left two unique
guarantees on the same column: the index (which the model defines) and an
extra constraint ``invites_code_key`` (which it does not). c3d4e5f6a7b8 is now
fixed for fresh databases; this revision removes the extra constraint from
Postgres databases that already ran the old version. Found by the Postgres run
of tests/test_migrations.py (P0-M1).

Downgrade is a no-op: the constraint only duplicated ``ix_invites_code``, which
still enforces uniqueness, and re-adding it would recreate the drift.

Revision ID: n4h5i6j7k8l9
Revises: m3g4h5i6j7k8
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "n4h5i6j7k8l9"
down_revision: str | Sequence[str] | None = "m3g4h5i6j7k8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop invites_code_key if it exists (Postgres only; SQLite never reports it by name)."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE invites DROP CONSTRAINT IF EXISTS invites_code_key")


def downgrade() -> None:
    """No-op: the dropped constraint duplicated the ix_invites_code unique index."""
