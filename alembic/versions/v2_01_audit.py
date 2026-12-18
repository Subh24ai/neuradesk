"""v2: hash-chained audit log, with v1 history as legacy events [S10].

The hash rule is written out here instead of imported from audit/, so a later change there
can't alter what this migration did.

Revision ID: v2_01_audit
Revises: q7k8l9m0n1o2
Create Date: 2026-12-15
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op
from core.db.audit_ddl import PROTECT, UNPROTECT

revision: str = "v2_01_audit"
down_revision: str | Sequence[str] | None = "q7k8l9m0n1o2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDS = ("object_id", "ticket_id", "run_id", "plan_id", "approval_id", "policy_decision_id")


def upgrade() -> None:
    """Create and protect the tables, then open every chain."""
    op.create_table(
        "audit_chain_heads",
        sa.Column("chain_id", sa.String(50), primary_key=True),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("head_hash", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("chain_id", sa.String(50), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("org_id", sa.String(36), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_type", sa.String(12), nullable=False),
        sa.Column("actor_id", sa.String(100), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("object_type", sa.String(30), nullable=True),
        sa.Column("object_id", sa.String(100), nullable=True),
        sa.Column("ticket_id", sa.String(36), nullable=True),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("plan_id", sa.String(36), nullable=True),
        sa.Column("approval_id", sa.String(36), nullable=True),
        sa.Column("policy_decision_id", sa.String(36), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("data", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("trace_id", sa.String(32), nullable=True),
        sa.Column("hash_version", sa.SmallInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("prev_hash", sa.LargeBinary(), nullable=False),
        sa.Column("row_hash", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("actor_type IN ('user','agent','integration','system')", name="ck_audit_events_actor_type"),
    )
    op.create_index("ux_audit_events_chain_seq", "audit_events", ["chain_id", "seq"], unique=True)
    op.create_index("ix_audit_events_org_time", "audit_events", ["org_id", "occurred_at"])
    op.create_index("ix_audit_events_ticket", "audit_events", ["ticket_id"])
    op.create_index("ix_audit_events_action_time", "audit_events", ["action", "occurred_at"])
    op.create_index("ix_audit_events_actor_time", "audit_events", ["actor_id", "occurred_at"])
    for statement in PROTECT:
        op.execute(statement)
    _backfill(op.get_bind())


def downgrade() -> None:
    """Drop the log. The two roles stay: they belong to the server, not to this database."""
    for statement in UNPROTECT:
        op.execute(statement)
    op.drop_table("audit_events")
    op.drop_table("audit_chain_heads")


def _backfill(conn: sa.Connection) -> None:
    """Open a chain per org and one for the platform, and add v1's approvals, resolutions and actions."""
    orgs = set(conn.execute(sa.text("SELECT id FROM organizations")).scalars())
    events: dict[str | None, list[dict[str, Any]]] = {org: [] for org in (None, *sorted(orgs))}

    def add(org: str | None, at: datetime, actor: tuple[str, str], action: str, ticket: str, **data: str) -> None:
        events[org if org in orgs else None].append({
            "occurred_at": at, "actor_type": actor[0], "actor_id": actor[1], "action": action,
            "object_type": "ticket", "object_id": ticket, "ticket_id": ticket, "data": {"source": "backfill", **data},
        })

    for t in conn.execute(sa.text("SELECT id, org_id, user_id, authorized_by, authorized_at, resolved_by, updated_at "
                                  "FROM tickets ORDER BY id")):
        if t.authorized_by and t.authorized_at:
            kind = "confirmation" if t.authorized_by == t.user_id else "approval"
            add(t.org_id, t.authorized_at, ("user", t.authorized_by), "legacy.approval.approved", t.id, kind=kind)
        if t.resolved_by:
            add(t.org_id, t.updated_at, ("user", t.resolved_by), "legacy.ticket.resolved", t.id)
    for a in conn.execute(sa.text("SELECT e.ticket_id, e.endpoint, e.status, e.updated_at, t.org_id FROM action_executions e "
                                  "LEFT JOIN tickets t ON t.id = e.ticket_id ORDER BY e.id")):
        add(a.org_id, a.updated_at, ("agent", "agent:v1"), f"legacy.tool.call.{a.status}", a.ticket_id, endpoint=a.endpoint)

    for org, found in events.items():
        _write_chain(conn, org, sorted(found, key=lambda e: e["occurred_at"]))


def _write_chain(conn: sa.Connection, org: str | None, events: list[dict[str, Any]]) -> None:
    """Write one chain from its opening event on."""
    chain = f"org:{org}" if org else "platform"
    opened = {"occurred_at": datetime.now(UTC), "actor_type": "system", "actor_id": "system:audit",
              "action": "chain.opened", "object_type": None, "data": {}}
    blank = dict.fromkeys((*_IDS, "reason", "trace_id"))
    prev = bytes(32)
    for seq, event in enumerate([opened, *events], start=1):
        row = {**blank, **event, "chain_id": chain, "org_id": org, "seq": seq, "hash_version": 1}
        hashed = {**row, "seq": str(seq), "hash_version": "1",
                  "occurred_at": row["occurred_at"].astimezone(UTC).isoformat(timespec="microseconds")}
        canonical = json.dumps(hashed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(prev + canonical.encode()).digest()
        values = {**row, "data": json.dumps(row["data"]), "prev_hash": prev, "row_hash": digest}
        marks = ", ".join("CAST(:data AS jsonb)" if c == "data" else f":{c}" for c in values)
        conn.execute(sa.text(f"INSERT INTO audit_events ({', '.join(values)}) VALUES ({marks})"), values)
        prev = digest
    conn.execute(sa.text("INSERT INTO audit_chain_heads (chain_id, seq, head_hash) VALUES (:c, :s, :h)"),
                 {"c": chain, "s": len(events) + 1, "h": prev})
