"""Add approvals, managers, assignment, response targets, feedback and retention periods.

Revision ID: u1o2p3q4r5s6
Revises: t0n1o2p3q4r5
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "u1o2p3q4r5s6"
down_revision = "t0n1o2p3q4r5"
branch_labels = None
depends_on = None

_COLUMNS: dict[str, dict[str, sa.types.TypeEngine]] = {
    "org_configs": {
        "auto_approve_leave_days": sa.Integer(),
        "auto_approve_access": sa.Text(),
        "approval_timeout_hours": sa.Integer(),
        "response_hours": sa.Text(),
        "keep_screenshots_days": sa.Integer(),
        "keep_tickets_days": sa.Integer(),
    },
    "users": {"manager_id": sa.String(length=36)},
    "tickets": {
        "assigned_to": sa.String(length=36),
        "due_at": sa.DateTime(timezone=True),
        "first_response_at": sa.DateTime(timezone=True),
        "overdue_alerted_at": sa.DateTime(timezone=True),
        "helpful": sa.Boolean(),
    },
}
# SQLite can't add a foreign key to an existing table.
_PEOPLE = (("users", "manager_id"), ("tickets", "assigned_to"))


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Idempotent: create_all may already have added the table."""
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    for table, columns in _COLUMNS.items():
        present = _columns(table)
        for name, kind in columns.items():
            if name not in present:
                op.add_column(table, sa.Column(name, kind, nullable=True))
                if postgres and (table, name) in _PEOPLE:
                    op.create_foreign_key(f"{table}_{name}_fkey", table, "users", [name], ["id"])
    op.create_index("ix_tickets_due_at", "tickets", ["due_at"], if_not_exists=True)
    if sa.inspect(bind).has_table("approvals"):
        return
    op.create_table(
        "approvals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("org_id", sa.String(length=36), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("ticket_id", sa.String(length=36), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column("requester_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approver_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("intent", sa.String(length=100), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("decided_by", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_approvals_org_id_status", "approvals", ["org_id", "status"])
    op.create_index("ix_approvals_status_expires_at", "approvals", ["status", "expires_at"])
    op.create_index("ix_approvals_ticket_id", "approvals", ["ticket_id"])
    op.create_index("ix_approvals_approver_id", "approvals", ["approver_id"])


def downgrade() -> None:
    """Remove the table and columns. Tickets that wait for approval go to the support team."""
    op.execute("UPDATE tickets SET status = 'escalated' WHERE status = 'awaiting_approval'")
    op.execute("UPDATE tickets SET status = 'cancelled' WHERE status = 'rejected'")
    op.drop_table("approvals")
    op.drop_index("ix_tickets_due_at", table_name="tickets", if_exists=True)
    for table, columns in _COLUMNS.items():
        present = _columns(table)
        for name in columns:
            if name in present:
                op.drop_column(table, name)
