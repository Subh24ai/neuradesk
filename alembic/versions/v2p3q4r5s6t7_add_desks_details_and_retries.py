"""Add support desks, private notes, unanswered questions, and what a ticket goes on from.

Revision ID: v2p3q4r5s6t7
Revises: u1o2p3q4r5s6
Create Date: 2026-12-25
"""

from __future__ import annotations

import re

import sqlalchemy as sa

from alembic import op

revision: str = "v2p3q4r5s6t7"
down_revision = "u1o2p3q4r5s6"
branch_labels = None
depends_on = None

_COLUMNS: dict[str, dict[str, sa.Column]] = {
    "tickets": {
        "desk": sa.Column("desk", sa.String(length=10), nullable=False, server_default="it"),
        "kb_gap": sa.Column("kb_gap", sa.Boolean(), nullable=True),
        "resume": sa.Column("resume", sa.Text(), nullable=True),
    },
    "ticket_comments": {
        "kind": sa.Column("kind", sa.String(length=20), nullable=False, server_default="message"),
    },
}
# As core/desks.py on the day of this change: tickets sorted later don't change it.
_HR_WORDS = re.compile(
    r"\b(?:hr|human\s+resources|pay\s?(?:roll|slips?|check|rise|day)|pay|paid|salary|salaries|wages?|bonus(?:es)?|"
    r"overtime|expenses?|reimburse\w*|pension|benefits?|insurance|compensation|"
    r"leave|holidays?|vacation|(?:day|days|time)\s+off|sick\w*|ill|illness|unwell|medical|doctor|hospital|disab\w+|"
    r"pregnan\w+|maternity|paternity|parental|bereavement|funeral|mental\s+health|stress\w*|burn(?:ed|t)?\s?-?out|"
    r"harass\w*|bull(?:y|ied|ying)|discriminat\w*|grievance|complain\w*|misconduct|disciplinary|"
    r"resign\w*|notice\s+period|terminat\w+|redundan\w+|employment|contract|probation|appraisal|"
    r"performance\s+review|promotion|maternal|visa|onboarding|work(?:ing)?\s+from\s+home|remote\s+work)\b", re.IGNORECASE)


def _present(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Idempotent. Existing leave and HR questions move to the HR desk."""
    new_desk = "desk" not in _present("tickets")
    for table, columns in _COLUMNS.items():
        present = _present(table)
        for name, column in columns.items():
            if name not in present:
                op.add_column(table, column.copy())
    op.create_index("ix_tickets_org_id_kb_gap", "tickets", ["org_id", "kb_gap"], if_not_exists=True)
    if not new_desk:
        return
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE tickets SET desk = 'hr' WHERE category = 'leave_approval'"))
    questions = bind.execute(sa.text(
        "SELECT id, raw_text FROM tickets WHERE category IS NULL OR category IN ('', 'unknown')")).all()
    hr = [{"id": i} for i, text in questions if _HR_WORDS.search(text or "")]
    if hr:
        bind.execute(sa.text("UPDATE tickets SET desk = 'hr' WHERE id = :id"), hr)


def downgrade() -> None:
    """Remove the columns. Private notes go too: the older app would show them to the employee."""
    op.execute("UPDATE tickets SET status = 'escalated' WHERE status = 'awaiting_details'")
    # Queued with an answer or for another try: the older app would start these from the beginning.
    op.execute("UPDATE tickets SET status = 'escalated' WHERE status = 'pending' AND resume IS NOT NULL")
    op.execute("DELETE FROM ticket_comments WHERE kind <> 'message'")
    op.execute("UPDATE users SET role = 'member' WHERE role IN ('it_support', 'hr_support')")
    op.drop_index("ix_tickets_org_id_kb_gap", table_name="tickets", if_exists=True)
    for table, columns in _COLUMNS.items():
        present = _present(table)
        for name in columns:
            if name in present:
                op.drop_column(table, name)
