"""Add embedded passages of documents, and indexes for the ticket lists.

Revision ID: t0n1o2p3q4r5
Revises: s9m0n1o2p3q4
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op
from api.models import Vector

revision: str = "t0n1o2p3q4r5"
down_revision = "s9m0n1o2p3q4"
branch_labels = None
depends_on = None

_TICKET_INDEXES = ("status", "org_id", "user_id")


def upgrade() -> None:
    """Idempotent: create_all may already have added the table."""
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if not sa.inspect(bind).has_table("kb_passages"):
        if postgres:
            op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.create_table(
            "kb_passages",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("org_id", sa.String(length=36), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("doc_id", sa.String(length=36),
                      sa.ForeignKey("org_knowledge_docs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("model", sa.String(length=200), nullable=False),
            sa.Column("embedding", Vector(), nullable=False),
        )
        op.create_index("ix_kb_passages_org_id", "kb_passages", ["org_id"])
        op.create_index("ix_kb_passages_doc_id", "kb_passages", ["doc_id"])
        if postgres:
            op.execute("CREATE INDEX ix_kb_passages_words ON kb_passages USING gin (to_tsvector('english', content))")
    for column in _TICKET_INDEXES:
        op.create_index(f"ix_tickets_{column}_created_at", "tickets", [column, "created_at"], if_not_exists=True)
    # The new indexes start with the same column, so they do the work of these.
    for column in ("org_id", "user_id"):
        op.drop_index(f"ix_tickets_{column}", table_name="tickets", if_exists=True)


def downgrade() -> None:
    """Remove the passages (they can be made again from the documents) and the indexes."""
    for column in ("org_id", "user_id"):
        op.create_index(f"ix_tickets_{column}", "tickets", [column], if_not_exists=True)
    for column in _TICKET_INDEXES:
        op.drop_index(f"ix_tickets_{column}_created_at", table_name="tickets", if_exists=True)
    op.drop_table("kb_passages")
