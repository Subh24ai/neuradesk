"""Add daily AI usage per organisation and an optional limit of its own.

Revision ID: p6j7k8l9m0n1
Revises: o5i6j7k8l9m0
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "p6j7k8l9m0n1"
down_revision = "o5i6j7k8l9m0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Idempotent: create_all may already have added the table."""
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("org_usage"):
        op.create_table(
            "org_usage",
            sa.Column("org_id", sa.String(length=36), sa.ForeignKey("organizations.id"), primary_key=True),
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("tokens", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("ai_calls", sa.Integer(), nullable=False, server_default="0"),
        )
    if "daily_token_limit" not in {c["name"] for c in insp.get_columns("org_configs")}:
        op.add_column("org_configs", sa.Column("daily_token_limit", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Remove both."""
    op.drop_column("org_configs", "daily_token_limit")
    op.drop_table("org_usage")
