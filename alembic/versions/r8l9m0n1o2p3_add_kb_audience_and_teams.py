"""Add who may use a document, and which team a person is in.

Revision ID: r8l9m0n1o2p3
Revises: q7k8l9m0n1o2
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "r8l9m0n1o2p3"
down_revision = "q7k8l9m0n1o2"
branch_labels = None
depends_on = None


def _missing(table: str, column: str) -> bool:
    return column not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Existing documents stay visible to everyone (idempotent)."""
    if _missing("org_knowledge_docs", "audience"):
        op.add_column("org_knowledge_docs",
                      sa.Column("audience", sa.String(length=20), nullable=False, server_default="everyone"))
    if _missing("org_knowledge_docs", "audience_teams"):
        op.add_column("org_knowledge_docs", sa.Column("audience_teams", sa.Text(), nullable=True))
    if _missing("users", "team"):
        op.add_column("users", sa.Column("team", sa.String(length=50), nullable=True))


def downgrade() -> None:
    """Remove the columns."""
    op.drop_column("users", "team")
    op.drop_column("org_knowledge_docs", "audience_teams")
    op.drop_column("org_knowledge_docs", "audience")
