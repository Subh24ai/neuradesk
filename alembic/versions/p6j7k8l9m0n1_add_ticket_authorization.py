"""Record who gave the go-ahead for a ticket's pending action, and when.

Revision ID: p6j7k8l9m0n1
Revises: o5i6j7k8l9m0
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "p6j7k8l9m0n1"
down_revision: str | Sequence[str] | None = "o5i6j7k8l9m0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add tickets.authorized_by and tickets.authorized_at."""
    with op.batch_alter_table("tickets") as batch:
        batch.add_column(sa.Column("authorized_by", sa.String(36), nullable=True))
        batch.add_column(sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key("fk_tickets_authorized_by_users", "users", ["authorized_by"], ["id"])


def downgrade() -> None:
    """Remove tickets.authorized_by and tickets.authorized_at."""
    with op.batch_alter_table("tickets") as batch:
        batch.drop_constraint("fk_tickets_authorized_by_users", type_="foreignkey")
        batch.drop_column("authorized_at")
        batch.drop_column("authorized_by")
