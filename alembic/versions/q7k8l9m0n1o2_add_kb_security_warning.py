"""Add the warning shown when a document gives instructions to the AI.

Revision ID: q7k8l9m0n1o2
Revises: p6j7k8l9m0n1
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "q7k8l9m0n1o2"
down_revision = "p6j7k8l9m0n1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the column (idempotent)."""
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("org_knowledge_docs")}
    if "security_warning" not in columns:
        op.add_column("org_knowledge_docs", sa.Column("security_warning", sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove the column."""
    op.drop_column("org_knowledge_docs", "security_warning")
