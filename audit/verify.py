"""Check that a chain is complete and unchanged [S10] (DATA_MODEL §4.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, union
from sqlalchemy.orm import Session

from audit.chain import GENESIS, HASHED_FIELDS, PLATFORM, chain_for, row_hash
from core.db.models import AuditChainHeadModel, AuditEventModel, OrganizationModel


@dataclass(frozen=True)
class ChainResult:
    """The outcome for one chain. ``first_broken_seq`` is where it stops matching."""

    chain_id: str
    ok: bool
    checked_rows: int
    head_seq: int
    first_broken_seq: int | None
    verified_at: datetime


def verify(session: Session, chain_id: str) -> ChainResult:
    """Recompute a chain from its first event and compare the last hash with the head.

    The head is read first and only rows up to it are checked, so events being written
    meanwhile don't matter. A chain without a head is broken: every org has one.
    """
    columns = AuditEventModel.__table__.c
    head = session.execute(
        select(AuditChainHeadModel.seq, AuditChainHeadModel.head_hash).where(AuditChainHeadModel.chain_id == chain_id)
    ).one_or_none()
    head_seq, head_hash = head or (0, GENESIS)
    rows = session.execute(
        select(AuditEventModel.__table__).where(columns.chain_id == chain_id, columns.seq <= head_seq).order_by(columns.seq),
        execution_options={"yield_per": 500},
    ).mappings()
    prev, checked, broken = GENESIS, 0, None
    for row in rows:
        expected = checked + 1
        if (
            row["seq"] != expected or row["prev_hash"] != prev
            or row["row_hash"] != row_hash(prev, {f: row[f] for f in HASHED_FIELDS})
        ):
            broken = expected
            break
        prev, checked = row["row_hash"], expected
    if broken is None and (head_seq == 0 or checked != head_seq):
        broken = checked + 1
    elif broken is None and prev != head_hash:
        broken = head_seq
    return ChainResult(chain_id, broken is None, checked, head_seq, broken, datetime.now(UTC))


def verify_all(session: Session) -> list[ChainResult]:
    """Verify the platform chain, every org's chain and any chain left without an org."""
    chains = set(session.scalars(union(select(AuditChainHeadModel.chain_id), select(AuditEventModel.chain_id))))
    chains |= {PLATFORM, *(chain_for(org) for org in session.scalars(select(OrganizationModel.id)))}
    return [verify(session, chain) for chain in sorted(chains)]
