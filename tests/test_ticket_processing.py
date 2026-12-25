"""Tests for connection-independent ticket processing (claim + _process_ticket).

Proves a ticket is processed to a terminal state with no WebSocket involved —
the decoupling that lets API clients and dropped connections still resolve.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
import api.models as models_mod
from api.main import _claim_ticket, _process_ticket
from api.models import Base, OrganizationModel, TicketModel, UserModel
from dspy_modules.triage import Triage


@pytest.fixture()
def processing_db(monkeypatch, tmp_path):
    """Point the module-level SessionLocal(s) at an isolated DB and seed a ticket."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'proc.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(main_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(models_mod, "SessionLocal", TestingSessionLocal)

    db = TestingSessionLocal()
    org = OrganizationModel(name="Proc Org", slug="proc-org", invite_code="proc-invite-123")
    db.add(org)
    db.flush()
    user = UserModel(
        email="worker-user@corp.com", hashed_password="x",
        is_verified=True, org_id=org.id, role="member",
    )
    db.add(user)
    db.flush()
    ticket = TicketModel(
        id="tkt-proc-001", user_id=user.id, org_id=org.id,
        raw_text="I forgot my password", channel="text", status="pending",
        created_at=datetime.now(UTC),
    )
    db.add(ticket)
    db.commit()
    db.close()
    return TestingSessionLocal


def test_claim_is_atomic_and_single_winner(processing_db) -> None:
    """Only the first _claim_ticket wins; a second call fails (no double-run)."""
    assert _claim_ticket("tkt-proc-001") is True
    assert _claim_ticket("tkt-proc-001") is False  # already 'processing'

    db = processing_db()
    try:
        assert db.get(TicketModel, "tkt-proc-001").status == "processing"
    finally:
        db.close()


def test_claim_missing_ticket_returns_false(processing_db) -> None:
    """Claiming a non-existent ticket does not raise and returns False."""
    assert _claim_ticket("does-not-exist") is False


@pytest.mark.asyncio
async def test_process_ticket_resolves_without_websocket(processing_db) -> None:
    """_process_ticket runs the full graph and persists a terminal result — no WS."""
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = MagicMock(content="Reset your password for {username}.")

    fake_retriever = MagicMock()
    fake_retriever.search.return_value = [
        {"source": "password-reset-runbook.md", "content": "Reset via the IT portal.", "score": 0.9},
    ]

    enterprise_ok = {"success": True, "action": "reset-password", "result": {"ref": "PWD-ABC"}}

    assert _claim_ticket("tkt-proc-001") is True
    with patch("agents.intake_node.classify", return_value=Triage("password_reset", 0.95)), \
         patch("agents.knowledge_node.get_retriever", return_value=fake_retriever), \
         patch("core.llm.get_llm", return_value=fake_llm), \
         patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value=enterprise_ok):
        result = await _process_ticket("tkt-proc-001")

    assert result["status"] == "resolved"

    db = processing_db()
    try:
        t = db.get(TicketModel, "tkt-proc-001")
        assert t.status == "resolved"
        assert t.category == "password_reset"
        assert t.resolution is not None
    finally:
        db.close()


# ── Regression: crashes and bursts must never leave tickets in a wrong state ──


def _seed(session_factory, ticket_id: str, status: str, created_ago_s: int, updated_ago_s: int) -> None:
    """Insert a ticket for the seeded user with explicit created/updated ages."""
    from datetime import timedelta

    db = session_factory()
    try:
        user = db.query(UserModel).first()
        now = datetime.now(UTC)
        db.add(TicketModel(
            id=ticket_id, user_id=user.id, org_id=user.org_id, raw_text="help",
            channel="text", status=status,
            created_at=now - timedelta(seconds=created_ago_s),
            updated_at=now - timedelta(seconds=updated_ago_s),
        ))
        db.commit()
    finally:
        db.close()


def _status(session_factory, ticket_id: str) -> str:
    """Return the persisted status of a ticket."""
    db = session_factory()
    try:
        return db.get(TicketModel, ticket_id).status
    finally:
        db.close()


@pytest.mark.asyncio
async def test_crash_mid_graph_marks_ticket_failed(processing_db) -> None:
    """A node raising after intake must end in 'failed', not a stuck 'retrieving'."""
    assert _claim_ticket("tkt-proc-001") is True
    with patch("agents.intake_node.classify", return_value=Triage("password_reset", 0.95)), \
         patch("agents.knowledge_node.get_retriever", side_effect=RuntimeError("index down")):
        result = await _process_ticket("tkt-proc-001")

    assert result["status"] == "failed"
    assert _status(processing_db, "tkt-proc-001") == "failed"


def test_recovery_leaves_queued_tickets_for_the_worker(processing_db) -> None:
    """A burst backlog: a ticket still 'pending' after the graph timeout is not failed."""
    _seed(processing_db, "tkt-queued", "pending", created_ago_s=600, updated_ago_s=600)
    main_mod._recover_stale_tickets()
    assert _status(processing_db, "tkt-queued") == "pending"


def test_recovery_times_out_from_claim_not_creation(processing_db) -> None:
    """A ticket claimed just now (e.g. a late confirm) is not failed for being old."""
    _seed(processing_db, "tkt-just-claimed", "processing", created_ago_s=900, updated_ago_s=5)
    _seed(processing_db, "tkt-dead-run", "processing", created_ago_s=900, updated_ago_s=900)
    main_mod._recover_stale_tickets()
    assert _status(processing_db, "tkt-just-claimed") == "processing"
    assert _status(processing_db, "tkt-dead-run") == "failed"


def test_recovery_fails_tickets_stuck_mid_graph(processing_db) -> None:
    """Legacy rows left in an intermediate graph status are recovered too."""
    _seed(processing_db, "tkt-stuck", "retrieving", created_ago_s=900, updated_ago_s=900)
    main_mod._recover_stale_tickets()
    assert _status(processing_db, "tkt-stuck") == "failed"


def test_claim_records_claim_time(processing_db) -> None:
    """The claim stamps updated_at so recovery measures time since the run started."""
    _seed(processing_db, "tkt-old", "pending", created_ago_s=900, updated_ago_s=900)
    assert _claim_ticket("tkt-old") is True
    main_mod._recover_stale_tickets()
    assert _status(processing_db, "tkt-old") == "processing"


# ── Database connections while the agents work ────────────────────────────────

def _graph_recording_connections(engine, held: list[int]) -> MagicMock:
    """A graph that notes how many pooled connections are in use while it runs."""
    async def _astream(*_args, **_kwargs):
        held.append(engine.pool.checkedout())
        yield {"action_node": {"status": "resolved", "category": "password_reset", "resolution": "Done"}}

    fake = MagicMock()
    fake.astream = _astream
    return fake


async def test_no_connection_is_held_while_the_agents_work(processing_db) -> None:
    """A few simultaneous tickets used to take every connection and freeze the server."""
    held: list[int] = []
    _claim_ticket("tkt-proc-001")
    with patch.object(main_mod, "langgraph_graph", _graph_recording_connections(processing_db.kw["bind"], held)):
        out = await _process_ticket("tkt-proc-001")
    assert out["status"] == "resolved" and held == [0]


def test_websocket_holds_no_connection_while_the_agents_work(processing_db) -> None:
    from fastapi.testclient import TestClient

    from api.auth import create_access_token

    held: list[int] = []
    with processing_db() as db:
        owner = db.query(UserModel).one()
        token = create_access_token(owner.id, owner.email, owner.org_id, "Proc Org", owner.role)
    with (patch.object(main_mod, "langgraph_graph", _graph_recording_connections(processing_db.kw["bind"], held)),
          TestClient(main_mod.app).websocket_connect("/ws/tkt-proc-001") as ws):
        ws.send_json({"token": token})
        while (msg := ws.receive_json()).get("status") != "complete":
            assert "error" not in msg, msg
    assert held == [0]
