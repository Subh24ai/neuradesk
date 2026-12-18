"""Append to the hash-chained audit log [S10] (DATA_MODEL §4.2, §4.3).

``append`` runs inside the caller's transaction, so a change and its event commit together or not
at all. It raises when the event can't be written; callers must let that stop the change.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from audit.actions import ACTIONS
from core import trace
from core.db.models import AuditChainHeadModel, AuditEventModel
from core.redaction import redact_pii

PLATFORM: str = "platform"
GENESIS: bytes = bytes(32)

# Every column except id, prev_hash and row_hash.
HASHED_FIELDS: tuple[str, ...] = tuple(
    c.name for c in AuditEventModel.__table__.columns if c.name not in ("id", "prev_hash", "row_hash")
)


class Actor(NamedTuple):
    """Who did it: ``type`` is user, agent, integration or system; ``id`` is an ID, never a name or email."""

    type: str
    id: str


def chain_for(org_id: str | None) -> str:
    """Return the chain an org's events go to; events without an org go to the platform's."""
    return f"org:{org_id}" if org_id else PLATFORM


def _plain(value: Any) -> Any:
    """Return ``value`` as the hash sees it: numbers as strings, times in UTC with microseconds."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, bool | str):
        return value
    return str(value)


def row_hash(prev_hash: bytes, fields: dict[str, Any]) -> bytes:
    """Return the hash that links one event to the one before it."""
    canonical = json.dumps(_plain(fields), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(prev_hash + canonical.encode()).digest()


def append(
    session: Session, *, org_id: str | None, actor: Actor, action: str,
    object_type: str | None = None, object_id: str | None = None, ticket_id: str | None = None,
    reason: str | None = None, data: dict[str, Any] | None = None,
) -> None:
    """Add one event to the org's chain, in the caller's transaction.

    Appends to one chain wait for each other until the caller commits, so call this last.

    Raises:
        ValueError: The action isn't in the catalogue, or the actor isn't an ID.
    """
    if action not in ACTIONS:
        raise ValueError(f"audit action {action!r} is not in audit/actions.py")
    if not actor.id or "@" in actor.id:
        raise ValueError("an audit actor must be an ID, not an email or a blank")
    chain = chain_for(org_id)
    heads = AuditChainHeadModel
    session.execute(pg_insert(heads).values(chain_id=chain, seq=0, head_hash=GENESIS).on_conflict_do_nothing())
    seq, prev = session.execute(
        select(heads.seq, heads.head_hash).where(heads.chain_id == chain).with_for_update()
    ).one()
    common = dict.fromkeys(HASHED_FIELDS) | {
        "chain_id": chain, "org_id": org_id, "hash_version": 1, "data": {},
        "trace_id": trace.trace_id(),
    }
    events = [{
        "actor_type": actor.type, "actor_id": actor.id, "action": action,
        "object_type": object_type, "object_id": object_id, "ticket_id": ticket_id,
        "reason": redact_pii(reason), "data": redact_pii(data or {}),
    }]
    if seq == 0:
        events.insert(0, {"actor_type": "system", "actor_id": "system:audit", "action": "chain.opened"})
    for event in events:
        seq += 1
        fields = {**common, **event, "seq": seq, "occurred_at": datetime.now(UTC)}
        # Floats would come back from jsonb written differently; store what was hashed.
        fields["data"] = _floats_as_text(fields["data"])
        digest = row_hash(prev, fields)
        session.execute(insert(AuditEventModel).values(**fields, prev_hash=prev, row_hash=digest))
        prev = digest
    session.execute(
        update(heads).where(heads.chain_id == chain).values(seq=seq, head_hash=prev, updated_at=func.now())
    )


def _floats_as_text(value: Any) -> Any:
    """Return ``value`` with floats and times as strings, ready for jsonb."""
    if isinstance(value, dict):
        return {str(k): _floats_as_text(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_floats_as_text(v) for v in value]
    return _plain(value) if isinstance(value, float | datetime) else value
