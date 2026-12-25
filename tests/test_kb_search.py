"""Documents are embedded once, and a search never leaves the company or the audience."""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import kb_search
from api.kb_search import index_document, index_missing, passages_of
from api.models import KnowledgePassageModel as Passage
from api.models import require_pgvector
from core.config import get_settings
from rag.retriever import get_retriever
from tests.kb_store import store

_LEAVE = "Employees receive twenty-five days of paid annual vacation per calendar year in this company."
_PAY = "Salary bands: level one earns 40,000 USD and level two earns 60,000 USD per year in total."


def _found(find, question: str) -> list[str]:
    return [text for _, text in find(question, get_retriever().embed([question])[0])]


@pytest.fixture
def embedded(monkeypatch):
    """Counts the texts that are embedded."""
    count = {"texts": 0}
    real = get_retriever().embed

    def embed(texts):
        count["texts"] += len(texts)
        return real(texts)

    monkeypatch.setattr(kb_search, "get_retriever", lambda: MagicMock(embed=embed))
    return count


def test_an_upload_is_embedded_once(auth_client, db_engine, embedded) -> None:
    """At the upload. Searches afterwards embed nothing but the question."""
    r = auth_client.post("/admin/kb", json={"title": "Leave", "content": _LEAVE})
    assert r.status_code == 201 and embedded["texts"] == 1
    S = sessionmaker(bind=db_engine)
    with S() as db:
        row = db.query(Passage).one()
        assert (row.content, row.doc_id) == (_LEAVE, r.json()["id"]) and len(row.embedding) == 768
        org_id = row.org_id
    for _ in range(2):
        assert _found(passages_of(org_id, [r.json()["id"]], S), "how much holiday do I get") == [_LEAVE]
    assert embedded["texts"] == 1


def test_deleting_a_document_removes_its_passages(auth_client, db_engine) -> None:
    doc = auth_client.post("/admin/kb", json={"title": "Leave", "content": _LEAVE}).json()
    assert auth_client.delete(f"/admin/kb/{doc['id']}").status_code == 204
    with sessionmaker(bind=db_engine)() as db:
        assert db.query(Passage).count() == 0


def test_an_upload_succeeds_when_embedding_fails(auth_client, monkeypatch) -> None:
    """The document is saved; the next ticket or migrate_db embeds it."""
    monkeypatch.setattr(kb_search, "get_retriever", MagicMock(side_effect=RuntimeError("model missing")))
    assert auth_client.post("/admin/kb", json={"title": "Leave", "content": _LEAVE}).status_code == 201


def test_documents_from_before_this_version_are_embedded_when_needed(db_engine, embedded) -> None:
    S, ids = store([{"title": "Leave", "content": _LEAVE}, {"title": "Pay", "content": _PAY}], sessionmaker(bind=db_engine))
    assert _found(passages_of("org-1", ids[:1], S), "holiday") == [_LEAVE]
    with S() as db:
        assert index_missing(db) == 1  # the other one, as scripts/migrate_db.py does
        assert index_missing(db) == 0 and index_document(db, ids[0]) == 0
        assert db.query(Passage).count() == 2


def test_another_model_embeds_the_documents_again(db_engine, monkeypatch) -> None:
    """Vectors of two models can't be compared."""
    S, ids = store([{"title": "Leave", "content": _LEAVE}], sessionmaker(bind=db_engine))
    passages_of("org-1", ids, S)
    monkeypatch.setattr(get_settings(), "embed_model", "another-model")
    monkeypatch.setattr(kb_search, "get_retriever",
                        lambda: MagicMock(embed=lambda texts: np.ones((len(texts), 4), dtype=np.float32) / 2))
    find = passages_of("org-1", ids, S)
    assert [t for _, t in find("holiday", np.ones(4, dtype=np.float32) / 2)] == [_LEAVE]
    with S() as db:
        assert [(p.model, len(p.embedding)) for p in db.query(Passage)] == [("another-model", 4)]


def test_a_search_stays_in_the_company_and_the_audience(db_engine) -> None:
    S = sessionmaker(bind=db_engine)
    _, mine = store([{"title": "Leave", "content": _LEAVE}, {"title": "Pay", "content": _PAY}], S)
    _, theirs = store([{"title": "Secret", "content": "The other company gives forty days of vacation to everyone."}], S, "org-2")
    with S() as db:
        assert index_missing(db) == 3
    question = "what does level two earn and how much vacation is there"
    assert _found(passages_of("org-1", mine[:1], S), question) == [_LEAVE]  # may not read Pay
    # Even if the other company's document got into the list.
    assert sorted(_found(passages_of("org-1", mine + theirs, S), question)) == sorted([_LEAVE, _PAY])


def test_keywords_find_what_meaning_misses(db_engine) -> None:
    """An exact code, far from the closest passages in meaning."""
    filler = [f"Printer model PX-{i} is looked after by the print desk and has a paper tray for {i} sheets." for i in range(60)]
    code = "The form for this purpose carries the number ZK4471 and is available from the registry on request."
    S, ids = store([{"title": "Printers", "content": "\n\n".join([*filler, code])}], sessionmaker(bind=db_engine))
    assert code in _found(passages_of("org-1", ids, S), "printer paper tray sheets print desk ZK4471")


@pytest.mark.parametrize("query", ["", "???", "a & b | !c", "it's 50% (off): 'x'\\", "日本語 überraschung"])
def test_any_text_can_be_searched(db_engine, query: str) -> None:
    S, ids = store([{"title": "It's 100%", "content": _LEAVE}], sessionmaker(bind=db_engine))
    assert _found(passages_of("org-1", ids, S), query) == [_LEAVE]


def test_a_postgres_without_pgvector_is_explained() -> None:
    engine = MagicMock()
    engine.dialect.name = "postgresql"
    engine.connect.return_value.__enter__.return_value.scalar.return_value = None
    with pytest.raises(RuntimeError, match="docker compose up -d --build db"):
        require_pgvector(engine)
    require_pgvector(create_engine("sqlite://"))


# ── The made-up sample policies ──────────────────────────────────────────────

@pytest.mark.parametrize(("demo", "answered"), [(True, True), (False, False)])
def test_sample_policies_answer_only_in_demo_mode(monkeypatch, demo: bool, answered: bool) -> None:
    """A real company without documents gets a person, not an invented policy."""
    from agents.graph import build_initial_state
    from agents.knowledge_node import knowledge_node

    monkeypatch.setattr(get_settings(), "demo_mode", demo)
    state = {**build_initial_state("How many days of annual leave do I get?", org_id="org-1"), "category": "unknown"}
    with patch("agents.knowledge_node.with_fallback", return_value="You get 20 days.") as ai:
        out = knowledge_node(state)  # type: ignore[arg-type]
    assert ai.called is answered and bool(out["kb_grounded"]) is answered


def test_preparing_a_long_document_does_not_crash_the_server() -> None:
    """With faiss loaded next to torch, 600 passages in one go killed the process on a Mac."""
    script = (
        "from rag.retriever import get_retriever\n"
        "texts = [f'Employees receive twenty-five days of vacation number {i}.' for i in range(600)]\n"
        "assert get_retriever().embed(texts).shape[0] == 600\n"
    )
    run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stderr[-2000:]
