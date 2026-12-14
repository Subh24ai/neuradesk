"""Shared harness: one organisation whose tickets run through the real graph and database.

Only the LLM classifier, the knowledge base and the enterprise HTTP call are replaced.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import agents.action_node as action_mod
import api.main as main_mod
import api.models as models_mod
from api.models import Base, OrganizationModel, TicketModel, UserModel

REQUESTER = "ada@corp.com"


REAL_POST = action_mod._post_enterprise  # before conftest replaces it in every test


class Desk:
    """One org, its members, and helpers to run a ticket end to end."""

    def __init__(self, session_factory: sessionmaker) -> None:
        self.session = session_factory
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.real_http = False  # True: use the real HTTP function (with pytest-httpx)

    async def _post(self, endpoint: str, payload: dict[str, Any], *_: Any, **__: Any) -> dict[str, Any]:
        self.calls.append((endpoint, payload))
        return {"success": True, "result": {}}

    async def submit(self, text: str, category: str, tid: str = "tkt-target") -> TicketModel:
        """Create a ticket from the requester and run it once."""
        with self.session() as db:
            user = db.query(UserModel).filter_by(email=REQUESTER).one()
            db.add(TicketModel(id=tid, user_id=user.id, org_id=user.org_id, raw_text=text,
                               channel="text", status="pending"))
            db.commit()
        return await self.run(tid, category)

    async def run(self, tid: str, category: str = "", *, confirmed: bool = False) -> TicketModel:
        """Claim and process a ticket (after the owner confirmed it, when ``confirmed``)."""
        retriever = MagicMock()
        retriever.search.return_value = []
        if confirmed:
            with self.session() as db:
                assert main_mod._queue_confirmed(db, tid, db.get(TicketModel, tid).user_id)
        assert main_mod._claim_ticket(tid)
        with patch("agents.intake_node.classify", return_value=(category, 0.95)), \
             patch("agents.knowledge_node.get_retriever", return_value=retriever), \
             patch("agents.action_node._post_enterprise", new=REAL_POST if self.real_http else AsyncMock(side_effect=self._post)):
            await main_mod._process_ticket(tid)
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
        for email, first, last in ((REQUESTER, "Ada", "Love"), ("bob@corp.com", "Bob", "Smith"),
                                   ("will@corp.com", "Will", "Grant"), ("ps@corp.com", "Priya", "Shah")):
            db.add(UserModel(email=email, hashed_password="x", first_name=first, last_name=last,
                             is_verified=True, org_id=org.id, role="member"))
        db.commit()
    yield Desk(factory)
    engine.dispose()
