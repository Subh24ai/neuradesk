"""Quality gate that needs no AI key: does the search find the right policy?

Runs in the normal test suite (real search models, no chat model). The answers written
by the AI are checked by tests/eval_ai_quality.py, which does need a key.
"""

import pytest

from core.config import get_settings
from rag.retriever import get_retriever
from tests.eval_kb_coverage import ANSWERABLE, DOCS, UNANSWERABLE
from tests.kb_store import passages

_cfg = get_settings()


@pytest.fixture(scope="module")
def results() -> dict[str, list[dict]]:
    """The three passages found for every labelled question."""
    retriever, own = get_retriever(), passages(DOCS)
    questions = [q for q, _ in ANSWERABLE] + UNANSWERABLE
    return {q: retriever.search(q, top_k=3, org_passages=own) for q in questions}


def test_the_answer_is_in_the_passages_found(results) -> None:
    missed = [q for q, fact in ANSWERABLE if not any(fact.lower() in c["content"].lower() for c in results[q])]
    assert len(missed) <= 1, f"The right passage was not found for: {missed}"


def test_answerable_questions_reach_the_ai(results) -> None:
    dropped = [q for q, _ in ANSWERABLE if results[q][0]["score"] < _cfg.rag_verify_floor]
    assert len(dropped) <= 1, f"Would be handed to a person without asking the AI: {dropped}"


def test_unrelated_questions_never_look_answered(results) -> None:
    wrong = {q: results[q][0]["score"] for q in UNANSWERABLE if results[q][0]["score"] >= -8.0}
    assert not wrong, f"Scored like a real answer: {wrong}"
