"""Finding the right policy among 600 passages when the question uses other words."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from api.models import Base, KnowledgePassageModel
from rag.retriever import get_retriever
from tests.kb_store import passages
from tests.large_handbook import CONFIRMING, POLICIES, handbook

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


@pytest.mark.parametrize("database", [
    "sqlite", pytest.param("postgresql", marks=pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL"))])
def test_reworded_questions_find_their_policy(database: str) -> None:
    """At least 90% of 80 questions, in two sets of 40: the policy is among the three passages the AI reads."""
    engine = None
    sessions = None
    if database == "postgresql":
        engine = create_engine(_PG_URL)
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
    try:
        find = passages(handbook(), sessions)
        if sessions:
            with sessions() as db:
                assert db.scalar(select(func.count()).select_from(KnowledgePassageModel)) == 600
        retriever = get_retriever()
        policies = [policy for policy, _ in POLICIES]
        for name, questions in (("tuned with", [q for _, q in POLICIES]), ("confirming", CONFIRMING)):
            missed = [q for policy, q in zip(policies, questions, strict=True)
                      if policy not in [c["content"] for c in retriever.search(q, top_k=3, org_passages=find)]]
            print(f"{database}, {name}: {len(questions) - len(missed)} of {len(questions)}; missed: {missed}")
            assert len(missed) <= 0.1 * len(questions), missed
    finally:
        if engine is not None:
            Base.metadata.drop_all(engine)
            engine.dispose()
