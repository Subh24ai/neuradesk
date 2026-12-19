"""Add login_attempts (wrong passwords per email address).

Revision ID: o5i6j7k8l9m0
Revises: n4h5i6j7k8l9
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "o5i6j7k8l9m0"
down_revision = "n4h5i6j7k8l9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table (idempotent — create_all may already have added it)."""
    if sa.inspect(op.get_bind()).has_table("login_attempts"):
        return
    op.create_table(
        "login_attempts",
        sa.Column("email", sa.String(length=255), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_login_attempts_last_attempt_at", "login_attempts", ["last_attempt_at"])


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("login_attempts")
