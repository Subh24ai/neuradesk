"""What the agents and the worker do is audited, and stops if it can't be [S10, T13, Q13]."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

import agents.action_node as action_mod
import audit
from audit.actions import ACTIONS
from core.db.models import ActionExecutionModel, AuditEventModel, TicketModel, UserModel
from tests.desk import Desk
from tests.test_no_mocks_in_production import _REQUESTS
from worker import runs
from worker.reconciler import fail_stale_tickets


def _events(desk: Desk, action: str) -> list[AuditEventModel]:
    """The org's events with this action, oldest first."""
    with desk.session() as db:
        return db.query(AuditEventModel).filter_by(action=action).order_by(AuditEventModel.seq).all()


def _statuses(desk: Desk) -> list[tuple[str, str]]:
    """Every recorded status change."""
    return [(e.data["before"], e.data["after"]) for e in _events(desk, "ticket.status_changed")]


def _break(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    """Make the audit log refuse one action, as a full disk or a lost grant would."""
    real = audit.append

    def append(*args: Any, **kwargs: Any) -> None:
        if kwargs["action"] == action:
            raise RuntimeError("audit log unavailable")
        real(*args, **kwargs)

    monkeypatch.setattr(audit, "append", append)


# ── The must-emit list from B1 (ROADMAP §0, B2) ───────────────────────────────


@pytest.mark.parametrize("intent", sorted(_REQUESTS))
async def test_every_production_hand_off_is_audited(desk: Desk, monkeypatch: pytest.MonkeyPatch, intent: str) -> None:
    """Gate 3d: one `executor.refused` event per hand-off, for each of the 8 actions."""
    monkeypatch.setenv("APP_ENV", "production")
    ticket = await desk.submit(_REQUESTS[intent], intent)
    (event,) = _events(desk, "executor.refused")
    assert (event.reason, event.ticket_id, event.actor_id) == ("no_real_system", ticket.id, "agent:v1")
    assert event.data == {"intent": intent, "authorized": False}


@pytest.mark.parametrize("intent, waits_for", [
    ("account_lock", "awaiting_confirmation"), ("account_delete", "awaiting_confirmation"),
    ("access_revoke", "awaiting_confirmation"), ("access_request", "awaiting_approval"),
])
async def test_hand_off_of_an_authorized_action_is_audited(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, intent: str, waits_for: str,
) -> None:
    """An action confirmed or approved earlier is refused too, and the event says it had a go-ahead."""
    text = "I need access to Salesforce" if intent == "access_request" else _REQUESTS[intent]
    ticket = await desk.submit(text, intent)
    assert ticket.status == waits_for
    monkeypatch.setenv("APP_ENV", "production")
    if waits_for == "awaiting_approval":
        with desk.session() as db:
            row = db.get(TicketModel, ticket.id)
            row.status, row.authorized_at = "pending", datetime.now(UTC)
            row.authorized_by = db.query(UserModel.id).filter_by(email="bob@corp.com").scalar()
            db.commit()
    done = await desk.run(ticket.id, intent, confirmed=waits_for == "awaiting_confirmation")
    assert done.status == "escalated" and desk.calls == []
    (event,) = _events(desk, "executor.refused")
    assert event.data == {"intent": intent, "authorized": True}


async def test_a_hand_off_that_cannot_be_audited_is_not_saved(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """Event and hand-off are one transaction."""
    monkeypatch.setenv("APP_ENV", "production")
    _break(monkeypatch, "executor.refused")
    with pytest.raises(RuntimeError, match="audit log unavailable"):
        await desk.submit(_REQUESTS["password_reset"], "password_reset")
    assert desk.ticket("tkt-target").status == "processing"  # the message stays in the queue


async def _refused_call(desk: Desk) -> None:
    """Reach the enterprise call in production, as if gate 3d had been skipped."""
    with desk.session() as db:
        org_id = db.query(UserModel.org_id).limit(1).scalar()
    call = {"endpoint": "/iam/lock-account", "payload": {"user_id": "ada@corp.com"}, "idempotency_key": "k"}
    with patch("agents.action_node._post_enterprise", new=AsyncMock()) as post, \
         pytest.raises(action_mod.MockInProductionError):
        await action_mod._execute(call, "t-9", "http://localhost:8001", org_id)  # type: ignore[arg-type]
    post.assert_not_called()


async def test_a_refused_enterprise_call_is_audited(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second line of defence leaves an event as well, without the payload."""
    monkeypatch.setenv("APP_ENV", "production")
    await _refused_call(desk)
    (event,) = _events(desk, "executor.refused")
    assert (event.reason, event.object_id, event.ticket_id) == ("no_real_system", "/iam/lock-account", "t-9")
    assert "ada@corp.com" not in str(event.data)


async def test_a_call_is_refused_even_if_that_cannot_be_audited(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """A broken audit log never turns a refusal into a call."""
    monkeypatch.setenv("APP_ENV", "production")
    _break(monkeypatch, "executor.refused")
    await _refused_call(desk)


# ── Runs ──────────────────────────────────────────────────────────────────────


async def test_a_run_leaves_its_whole_history(desk: Desk) -> None:
    """Claim, call, answer and result, in order, in a chain that verifies."""
    ticket = await desk.submit("I forgot my password", "password_reset")
    with desk.session() as db:
        events = db.query(AuditEventModel).filter_by(ticket_id=ticket.id).order_by(AuditEventModel.seq).all()
        assert [e.action for e in events] == [
            "ticket.status_changed", "tool.call.started", "tool.call.succeeded", "ticket.status_changed"]
        assert audit.verify(db, audit.chain_for(ticket.org_id)).ok
    assert _statuses(desk) == [("pending", "processing"), ("processing", "resolved")]


async def test_a_question_to_a_person_is_audited(desk: Desk) -> None:
    """`approval.requested` says what was asked."""
    await desk.submit("Lock my account", "account_lock")
    (event,) = _events(desk, "approval.requested")
    assert event.data == {"kind": "confirmation", "intent": "account_lock", "resources": []}


async def test_split_requests_are_audited(desk: Desk) -> None:
    """A ticket the agent creates has a `ticket.created` event that names its parent."""
    state = {"status": "resolved", "category": "password_reset", "resolution": "Done.",
             "extra_requests": ["install Slack on my laptop"]}
    ticket = await desk.submit("I forgot my password", "password_reset")
    with desk.session() as db:
        db.get(TicketModel, ticket.id).status = "pending"
        db.commit()
    lease = runs.claim(ticket.id)
    assert lease is not None
    runs._save(ticket.id, lease, None, state, None, "")
    with desk.session() as db:
        children = [t.id for t in db.query(TicketModel).filter(TicketModel.id != ticket.id)]
    assert children and [(e.ticket_id, e.data["split_from"]) for e in _events(desk, "ticket.created")] == [
        (c, ticket.id) for c in children]


async def test_a_dead_run_is_audited_when_it_is_failed(desk: Desk) -> None:
    """The reconciler's change has an event."""
    with desk.session() as db:
        user = db.query(UserModel).first()
        db.add(TicketModel(id="t-dead", user_id=user.id, org_id=user.org_id, raw_text="x", status="processing",
                           updated_at=datetime.now(UTC) - timedelta(days=1)))
        db.commit()
    fail_stale_tickets()
    (event,) = _events(desk, "ticket.status_changed")
    assert (event.actor_id, event.data["after"]) == ("system:reconciler", "failed")


# ── Fail closed: no event, no action ──────────────────────────────────────────


async def test_no_action_without_its_audit_event(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """The v1 action path: if `tool.call.started` can't be written, nothing is sent and a person takes over."""
    _break(monkeypatch, "tool.call.started")
    ticket = await desk.submit("I forgot my password", "password_reset")
    assert desk.calls == [] and ticket.status == "escalated"
    with desk.session() as db:
        assert db.query(ActionExecutionModel).count() == 0


async def test_an_unrecorded_success_is_not_reported_as_done(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """The call went out but its event failed: a person checks it, and a re-run reuses the same key."""
    _break(monkeypatch, "tool.call.succeeded")
    ticket = await desk.submit("I forgot my password", "password_reset")
    assert len(desk.calls) == 1 and ticket.status == "escalated"
    assert "couldn't record" in ticket.escalation_reason
    with desk.session() as db:
        assert db.query(ActionExecutionModel).one().status == "started"


async def test_no_claim_without_its_audit_event(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run doesn't start unless that is recorded."""
    _break(monkeypatch, "ticket.status_changed")
    with pytest.raises(RuntimeError, match="audit log unavailable"):
        await desk.submit("I forgot my password", "password_reset")
    assert desk.calls == [] and desk.ticket("tkt-target").status == "pending"
    assert runs.already_done(runs.MessageRef("runs", "1")) is False


# ── The catalogue ─────────────────────────────────────────────────────────────


def _actions_in_code() -> set[str]:
    """Every string in the code that looks like an audit action, f-strings with a known set of endings included."""
    root = Path(__file__).resolve().parent.parent
    found: set[str] = set()
    for package in ("agents", "api", "audit", "events", "worker"):
        for path in (root / package).rglob("*.py"):
            if path.name == "actions.py":
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    found.add(node.value)
    if "tool.call." in found:
        found |= {"tool.call.succeeded", "tool.call.failed"}
    return found


def test_audit_covers_policy_approvals_denials_sensitive_reads() -> None:
    """Each kind the design requires exists, and each listed action is written somewhere.

    `append` refuses anything that isn't listed, so together the list is exactly what the code can
    write. Policy decisions (`policy.decided`) join it with the policy engine in B5.
    """
    assert set(ACTIONS.values()) == {"state_change", "approval", "denial", "tool_call", "sensitive_read", "legacy"}
    written = _actions_in_code()
    assert {a for a, kind in ACTIONS.items() if kind != "legacy" and a not in written} == set()
