"""Add the audit log.

Revision ID: s9m0n1o2p3q4
Revises: r8l9m0n1o2p3
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "s9m0n1o2p3q4"
down_revision = "r8l9m0n1o2p3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table (idempotent: create_all may already have added it)."""
    if sa.inspect(op.get_bind()).has_table("audit_events"):
        return
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("actor_email", sa.String(length=255), nullable=False),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("target", sa.String(length=255), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_org_id", "audit_events", ["org_id"])
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("audit_events")
