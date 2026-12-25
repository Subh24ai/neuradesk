"""Two organisations with people in them, for tests of what they do to each other's tickets."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
import api.models as models_mod
from api.auth import create_access_token
from api.main import app
from api.models import ApprovalModel, AuditEventModel, OrganizationModel, TicketModel, UserModel
from dspy_modules.triage import Triage

PEOPLE = {  # name → (organisation, role)
    "ada": ("a", "member"), "mona": ("a", "member"), "nils": ("a", "member"),
    "boss": ("a", "admin"), "vera": ("a", "admin"), "eve": ("b", "admin"),
}


class Company:
    """Two organisations, their people, and short ways to act as any of them."""

    def __init__(self, sessions, client: TestClient) -> None:
        self.S, self.client, self.mails = sessions, client, []
        with self.S() as db:
            for org in ("a", "b"):
                db.add(OrganizationModel(id=org, name=f"Org {org}", slug=org, invite_code=f"invite-{org}"))
            db.flush()
            for name, (org, role) in PEOPLE.items():
                db.add(UserModel(id=name, email=f"{name}@{org}.com", first_name=name.title(), hashed_password="x",
                                 is_verified=True, org_id=org, role=role))
            db.commit()

    def edit(self, model, key, **values) -> None:
        with self.S() as db:
            row = db.get(model, key)
            if row is None:
                db.add(model(org_id=key, **values))
            else:
                for k, v in values.items():
                    setattr(row, k, v)
            db.commit()

    def get(self, model, key):
        with self.S() as db:
            return db.get(model, key)

    def approval(self) -> ApprovalModel:
        with self.S() as db:
            return db.query(ApprovalModel).order_by(ApprovalModel.created_at.desc()).first()

    def call(self, who: str, method: str, path: str, **body):
        org, role = PEOPLE[who]
        token = create_access_token(who, f"{who}@{org}.com", org, f"Org {org}", role)
        return self.client.request(method, path, headers={"Authorization": f"Bearer {token}"},
                                   **({"json": body} if body else {}))

    def decide(self, who: str, approve: bool = True, comment: str | None = None):
        return self.call(who, "POST", f"/approvals/{self.approval().id}/decision", approve=approve, comment=comment)

    async def send(self, text: str, who: str = "ada", ticket_id: str = "t1") -> dict:
        with self.S() as db:
            db.add(TicketModel(id=ticket_id, user_id=who, org_id=PEOPLE[who][0], raw_text=text, channel="text"))
            db.commit()
        return await self.run(ticket_id)

    async def run(self, ticket_id: str = "t1") -> dict:
        """What the background worker does with a queued ticket."""
        assert main_mod._claim_ticket(ticket_id)
        return await main_mod._process_ticket(ticket_id)

    def audit(self) -> list[str]:
        with self.S() as db:
            return [e.action for e in db.query(AuditEventModel).order_by(AuditEventModel.id)]


@pytest.fixture
def co(override_db, db_engine, monkeypatch):
    sessions = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)
    monkeypatch.setattr(main_mod, "SessionLocal", sessions)
    monkeypatch.setattr(models_mod, "SessionLocal", sessions)
    monkeypatch.setattr(main_mod, "start_slow", lambda f, *a: f(*a))
    company = Company(sessions, TestClient(app))

    def classify(text: str) -> Triage:
        return Triage("leave_approval" if "leave" in text else "access_request", 0.95, [])

    retriever = MagicMock()
    retriever.search.return_value = []
    with patch("agents.intake_node.classify", side_effect=classify) as company.ai, \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}) as company.post, \
         patch("api.approvals.send_notice", side_effect=lambda *a: company.mails.append(a)), \
         patch("api.resume.send_notice", side_effect=lambda *a: company.mails.append(a)), \
         patch("api.approvals.send_escalation_alert", side_effect=lambda *a: company.mails.append(a)), \
         patch.object(main_mod, "send_ticket_notification"):
        yield company
