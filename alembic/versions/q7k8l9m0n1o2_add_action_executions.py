"""Add action_executions: one row per idempotency key sent to the enterprise API.

Revision ID: q7k8l9m0n1o2
Revises: p6j7k8l9m0n1
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "q7k8l9m0n1o2"
down_revision: str | Sequence[str] | None = "p6j7k8l9m0n1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table."""
    op.create_table(
        "action_executions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("ticket_id", sa.String(36), nullable=False),
        sa.Column("endpoint", sa.String(100), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_action_executions_idempotency_key", "action_executions", ["idempotency_key"], unique=True)
    op.create_index("ix_action_executions_ticket_id", "action_executions", ["ticket_id"])


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("action_executions")
