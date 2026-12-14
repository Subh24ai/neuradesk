"""Audit problem 1: an action may only hit the user and the resource the ticket names.

Runs tickets through the real processing path (graph, database, confirm) with only
the LLM classifier, the knowledge base and the enterprise HTTP call replaced.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
import api.models as models_mod
from api.models import Base, OrganizationModel, TicketModel, UserModel

_REQUESTER = "ada@corp.com"


class Desk:
    """One org, its members, and helpers to run a ticket end to end."""

    def __init__(self, session_factory: sessionmaker) -> None:
        self.session = session_factory
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def _post(self, endpoint: str, payload: dict[str, Any], *_: Any, **__: Any) -> dict[str, Any]:
        self.calls.append((endpoint, payload))
        return {"success": True, "result": {}}

    async def submit(self, text: str, category: str, tid: str = "tkt-target") -> TicketModel:
        """Create a ticket from the requester and run it once."""
        with self.session() as db:
            user = db.query(UserModel).filter_by(email=_REQUESTER).one()
            db.add(TicketModel(id=tid, user_id=user.id, org_id=user.org_id, raw_text=text,
                               channel="text", status="pending"))
            db.commit()
        return await self.run(tid, category)

    async def run(self, tid: str, category: str = "", *, confirmed: bool = False) -> TicketModel:
        """Claim and process a ticket (after the owner confirmed it, when ``confirmed``)."""
        retriever = MagicMock()
        retriever.search.return_value = []
        assert main_mod._claim_ticket(tid, "awaiting_confirmation" if confirmed else "pending")
        with patch("agents.intake_node.classify", return_value=(category, 0.95)), \
             patch("agents.knowledge_node.get_retriever", return_value=retriever), \
             patch("agents.action_node._post_enterprise", new=AsyncMock(side_effect=self._post)):
            await main_mod._process_ticket(tid, resume_confirmed=confirmed)
        return self.ticket(tid)

    def ticket(self, tid: str) -> TicketModel:
        """Read a ticket back."""
        with self.session() as db:
            return db.get(TicketModel, tid)


@pytest.fixture()
def desk(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[Desk]:
    """An org whose members are Ada (the requester), Bob Smith, Will Grant and Priya Shah."""
    engine = create_engine(f"sqlite:///{tmp_path / 'targets.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main_mod, "SessionLocal", factory)
    monkeypatch.setattr(models_mod, "SessionLocal", factory)
    with factory() as db:
        org = OrganizationModel(name="Corp", slug="corp", invite_code="corp-invite-1")
        db.add(org)
        db.flush()
        for email, first, last in ((_REQUESTER, "Ada", "Love"), ("bob@corp.com", "Bob", "Smith"),
                                   ("will@corp.com", "Will", "Grant"), ("ps@corp.com", "Priya", "Shah")):
            db.add(UserModel(email=email, hashed_password="x", first_name=first, last_name=last,
                             is_verified=True, org_id=org.id, role="member"))
        db.commit()
    yield Desk(factory)
    engine.dispose()


# ── The two audit cases ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_finance_drive_revoke_removes_only_the_finance_drive(desk: Desk) -> None:
    """The prompt names the drive, and the confirmed call is for that drive, not 'all-systems'."""
    t = await desk.submit("Please remove my access to the Finance shared drive", "access_revoke")
    assert t.status == "awaiting_confirmation" and desk.calls == []
    assert "Finance shared drive" in t.escalation_reason

    t = await desk.run(t.id, confirmed=True)
    assert t.status == "resolved"
    assert [(e, p["user_id"], p["resource"]) for e, p in desk.calls] == [
        ("/iam/revoke-access", _REQUESTER, "Finance shared drive")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "reset password for bob",
    "Reset bob smith password",
    "reset bobs password",
    "i need you to reset the password for zork",  # not a known user either
    "reset the password of my new analyst",
    "I think bob is locked out, please reset password",
    "Priya can't log in, reset the password",
    "Réinitialiser le mot de passe de Bob",
    "Passwort für bob zurücksetzen",
])
async def test_reset_password_for_bob_never_resets_the_requester(desk: Desk, text: str) -> None:
    """A ticket that names another user, in any case or language, goes to a human."""
    t = await desk.submit(text, "password_reset")
    assert t.status == "escalated", t.status
    assert desk.calls == []


# ── Other intents, same rule ─────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "category"), [
    ("lock bob account", "account_lock"),
    ("delete the account of zork", "account_delete"),
    ("remove access to Zoom from bob", "access_revoke"),
    ("give bob access to Slack", "access_request"),
    ("I want zork to have access to Slack", "access_request"),
    ("book leave for bob from 22 December to 24 December", "leave_approval"),
    ("annual leave for zork 22 December to 24 December", "leave_approval"),
])
async def test_actions_for_someone_else_escalate(desk: Desk, text: str, category: str) -> None:
    """Nothing is done, or offered for confirmation, on the requester's account."""
    t = await desk.submit(text, category)
    assert t.status == "escalated", t.status
    assert desk.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "I forgot my password and can't log in to my corporate email account.",
    "My Active Directory password expired overnight and I'm locked out of all systems.",
    "I entered my password wrong too many times and my account is now locked.",
    "Password reset please",
    "Will you reset my password?",  # a colleague is called Will
    "Reset my password for Outlook",
    "Reset the password for my Jira account",
])
async def test_own_password_reset_still_runs(desk: Desk, text: str) -> None:
    """Everyday self-service wording is not mistaken for a request about someone else."""
    t = await desk.submit(text, "password_reset")
    assert t.status == "resolved", t.escalation_reason
    assert [p["user_id"] for _, p in desk.calls] == [_REQUESTER]


# ── Resources ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "Remove my access",
    "Revoke my access to the thing Jim showed us",
    "Remove my access to all systems",
    "Remove my Jira admin access",  # not the same as all of Jira
    "Remove my access to Zoom and the purple dashboard",
])
async def test_unclear_resource_is_never_guessed(desk: Desk, text: str) -> None:
    """No known system named: ask which one. Never 'all-systems', never a partial match."""
    t = await desk.submit(text, "access_revoke")
    assert t.status == "escalated"
    assert "which system" in t.escalation_reason.lower()
    assert desk.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "resources"), [
    ("I need access", []),
    ("Give me Slack access", ["Slack"]),
    ("I need access to Slack and Zoom", ["Slack", "Zoom"]),
])
async def test_access_request_uses_known_resources_only(desk: Desk, text: str, resources: list[str]) -> None:
    """'corporate-systems' is gone: without a resource the ticket asks which one."""
    t = await desk.submit(text, "access_request")
    assert [p["resource"] for _, p in desk.calls] == resources
    assert t.status == ("resolved" if resources else "escalated")


@pytest.mark.asyncio
async def test_confirm_runs_exactly_what_was_shown(desk: Desk) -> None:
    """'Remove my access to Zoom and install Slack': the stored action is Zoom, whatever the text says."""
    t = await desk.submit("Remove my access to Zoom and install Slack", "access_revoke")
    assert t.status == "awaiting_confirmation" and "Zoom" in t.escalation_reason
    assert "Slack" not in t.escalation_reason
    with desk.session() as db:  # even if the text changes between prompt and click
        db.get(TicketModel, t.id).raw_text = "Remove my access to Jira"
        db.commit()
    await desk.run(t.id, confirmed=True)
    assert [p["resource"] for _, p in desk.calls] == ["Zoom"]


@pytest.mark.asyncio
async def test_confirm_without_a_matching_stored_action_escalates(desk: Desk) -> None:
    """A confirmed ticket whose stored action is missing or for another user does nothing."""
    t = await desk.submit("Remove my access to Zoom", "access_revoke")
    with desk.session() as db:
        row = db.get(TicketModel, t.id)
        row.pending_action = {**row.pending_action, "user_id": "bob@corp.com"}
        db.commit()
    t = await desk.run(t.id, confirmed=True)
    assert t.status == "escalated" and desk.calls == []


@pytest.mark.asyncio
async def test_member_lookup_failure_escalates(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """If known users can't be checked, a human decides."""
    import agents.targets as targets

    monkeypatch.setattr(targets, "_mentioned_member", MagicMock(side_effect=RuntimeError("db down")))
    t = await desk.submit("Reset my password", "password_reset")
    assert t.status == "escalated" and desk.calls == []
