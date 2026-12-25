"""An organisation with documents in a small database of its own, for tests and evals."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from api.kb_search import FindPassages, passages_of
from api.models import Base, OrganizationModel, OrgKnowledgeDocModel


def store(docs: list[dict[str, str]], sessions: sessionmaker[Session] | None = None,
          org_id: str = "org-1") -> tuple[sessionmaker[Session], list[str]]:
    """Save documents (title and content). Returns (its sessions, the documents' IDs)."""
    if sessions is None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add(OrganizationModel(id=org_id, name=org_id, slug=org_id, invite_code=org_id))
        db.flush()
        rows = [OrgKnowledgeDocModel(org_id=org_id, title=d["title"], content=d["content"]) for d in docs]
        db.add_all(rows)
        db.commit()
        return sessions, [r.id for r in rows]


def passages(docs: list[dict[str, str]], sessions: sessionmaker[Session] | None = None) -> FindPassages:
    """The search in these documents, as HybridRetriever.search takes it."""
    sessions, ids = store(docs, sessions)
    return passages_of("org-1", ids, sessions)
