"""Store the exact action a ticket is waiting to have confirmed.

Revision ID: o5i6j7k8l9m0
Revises: n4h5i6j7k8l9
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "o5i6j7k8l9m0"
down_revision: str | Sequence[str] | None = "n4h5i6j7k8l9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add tickets.pending_action."""
    op.add_column("tickets", sa.Column("pending_action", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Remove tickets.pending_action."""
    op.drop_column("tickets", "pending_action")
