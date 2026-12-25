"""Which knowledge base documents a person may get answers from."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Row
from sqlalchemy.orm import Session

from api.models import OrgKnowledgeDocModel, UserModel


def may_read(doc: OrgKnowledgeDocModel | Row[Any], user: UserModel | None) -> bool:
    """Admins manage the knowledge base, so they can read all of it.

    Without a known person (another program asking), only documents for everyone count.
    An unknown audience counts as restricted.
    """
    if doc.audience == "everyone":
        return True
    if user is None:
        return False
    if user.role == "admin":
        return True
    if doc.audience != "teams" or not user.team:
        return False
    return user.team.casefold() in {t.casefold() for t in json.loads(doc.audience_teams or "[]")}


def readable_docs(db: Session, org_id: str, user: UserModel | None) -> tuple[list[str], bool]:
    """Return (IDs of the documents this person may use, whether the organisation has any at all).

    The second value matters when everything is hidden from someone: they must not get
    an answer from the bundled sample policies instead.
    """
    rows = db.query(
        OrgKnowledgeDocModel.id, OrgKnowledgeDocModel.audience, OrgKnowledgeDocModel.audience_teams
    ).filter(OrgKnowledgeDocModel.org_id == org_id).all()
    return [r.id for r in rows if may_read(r, user)], bool(rows)
