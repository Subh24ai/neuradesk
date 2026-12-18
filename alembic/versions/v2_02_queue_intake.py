"""v2: outbox, message and intake de-duplication, and the per-org kill-switch row [P2, C8, S11].

Revision ID: v2_02_queue_intake
Revises: v2_01_audit
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "v2_02_queue_intake"
down_revision: str | Sequence[str] | None = "v2_01_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECKS = {
    "ck_tickets_kind": "kind IN ('request','question','incident')",
    "ck_tickets_source": "source IN ('portal','api','alert','a2a','servicenow','slack','email')",
    "ck_tickets_requester_type": "requester_type IN ('user','integration')",
}


def upgrade() -> None:
    """Create the tables, extend tickets and give every org its controls row."""
    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("stream", sa.String(30), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("traceparent", sa.String(55), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_outbox_unpublished", "outbox", ["id"], postgresql_where=sa.text("published_at IS NULL"))
    op.create_index("ix_outbox_ticket", "outbox", [sa.text("(payload ->> 'ticket_id')")])
    op.create_table(
        "processed_messages",
        sa.Column("consumer", sa.String(30), primary_key=True),
        sa.Column("message_id", sa.String(64), primary_key=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "inbound_sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("secret_ref", sa.String(255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint("type IN ('alertmanager','grafana')", name="ck_inbound_sources_type"),
    )
    op.create_table(
        "inbound_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=True),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_id", sa.String(36), nullable=True),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signature_ok", sa.Boolean(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("ticket_id", sa.String(36), nullable=True),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.CheckConstraint("outcome IN ('created','attached','duplicate','rejected')", name="ck_inbound_events_outcome"),
    )
    op.create_index("ux_inbound_events_key", "inbound_events", ["org_id", "source_type", "external_id"],
                    unique=True, postgresql_nulls_not_distinct=True)
    op.create_table(
        "org_controls",
        sa.Column("org_id", sa.String(36), primary_key=True),
        sa.Column("autonomy_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("paused_by", sa.String(36), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.execute("INSERT INTO org_controls (org_id) SELECT id FROM organizations")

    op.add_column("tickets", sa.Column("kind", sa.String(12), nullable=False, server_default="request"))
    op.add_column("tickets", sa.Column("source", sa.String(20), nullable=False, server_default="portal"))
    op.add_column("tickets", sa.Column("requester_type", sa.String(12), nullable=False, server_default="user"))
    op.add_column("tickets", sa.Column("inbound_source_id", sa.String(36),
                                       sa.ForeignKey("inbound_sources.id"), nullable=True))
    op.add_column("tickets", sa.Column("dedup_key", sa.String(255), nullable=True))
    for name, rule in _CHECKS.items():
        op.create_check_constraint(name, "tickets", rule)
    op.create_index("ux_tickets_dedup", "tickets", ["org_id", "dedup_key"], unique=True,
                    postgresql_where=sa.text("dedup_key IS NOT NULL AND status NOT IN ('resolved','cancelled')"))


def downgrade() -> None:
    """Remove the columns and tables. Unpublished messages are lost; their tickets stay 'pending' for the v1 worker."""
    op.drop_index("ux_tickets_dedup", table_name="tickets")
    for name in _CHECKS:
        op.drop_constraint(name, "tickets", type_="check")
    for column in ("dedup_key", "inbound_source_id", "requester_type", "source", "kind"):
        op.drop_column("tickets", column)
    for table in ("org_controls", "inbound_events", "inbound_sources", "processed_messages", "outbox"):
        op.drop_table(table)
