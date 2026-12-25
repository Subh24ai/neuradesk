"""Search in an organisation's own documents, by meaning and by keywords.

Documents are split into passages and embedded once, after the upload. PostgreSQL keeps
the vectors (pgvector) and does both searches; SQLite, for tests, does them in Python.

Every query is limited twice: to the organisation (by its filter and by row-level
security) and to the documents the person may read.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import numpy as np
import structlog
from rank_bm25 import BM25Okapi
from sqlalchemy import Engine, delete, literal, select, text
from sqlalchemy.orm import Session, sessionmaker

import api.models as models
from api.models import KnowledgePassageModel as Passage
from api.models import OrgKnowledgeDocModel as Doc
from api.row_security import limit_to_org
from core.config import get_settings
from rag.loader import chunk_text
from rag.retriever import get_retriever

log = structlog.get_logger(__name__)

# From each of the two searches; the reranker then reads all of them.
CANDIDATES = 20

# Each word counts more the fewer passages have it: a rare name or error code says more than
# "request". PostgreSQL's own ts_rank doesn't do that.
_BY_WORDS = text("""
    WITH hits AS (
        SELECT p.id, word FROM unnest(CAST(:words AS text[])) AS word
        JOIN kb_passages p ON to_tsvector('english', p.content) @@ plainto_tsquery('english', word)
        WHERE p.org_id = :org AND p.doc_id = ANY(CAST(:docs AS varchar[])) AND p.model = :model
    ), weights AS (SELECT word, 1.0 / count(*) AS weight FROM hits GROUP BY word),
    best AS (
        SELECT id, sum(weight) AS score FROM hits JOIN weights USING (word)
        GROUP BY id ORDER BY score DESC, id LIMIT :limit
    )
    SELECT d.title, p.content FROM best JOIN kb_passages p USING (id) JOIN org_knowledge_docs d ON d.id = p.doc_id
    ORDER BY best.score DESC, best.id
""")

# (query, its vector) → [(source, text)]
FindPassages = Callable[[str, np.ndarray], list[tuple[str, str]]]


def index_document(db: Session, doc_id: str) -> int:
    """Split and embed one document, unless that is done already. Returns the passages added."""
    model = get_settings().embed_model
    # Locked, so that two tickets arriving together don't index the same document twice.
    doc = db.scalar(select(Doc).where(Doc.id == doc_id).with_for_update())
    if doc is None or db.scalar(select(Passage.id).where(Passage.doc_id == doc_id, Passage.model == model).limit(1)):
        db.commit()
        return 0
    texts = chunk_text(doc.content)
    # The title says what a passage is about when its text doesn't ("Parking" / "It costs 20 USD").
    vectors = get_retriever().embed([f"{doc.title}\n{t}" for t in texts]) if texts else []
    db.execute(delete(Passage).where(Passage.doc_id == doc_id))  # made with another model
    db.add_all(
        Passage(org_id=doc.org_id, doc_id=doc.id, position=i, content=text, model=model, embedding=vector.tolist())
        for i, (text, vector) in enumerate(zip(texts, vectors, strict=True))
    )
    db.commit()
    log.info("kb_search.indexed", doc_id=doc_id, passages=len(texts))
    return len(texts)


def index_missing(db: Session, doc_ids: list[str] | None = None) -> int:
    """Index the documents that have no passages yet (all of them, or those given)."""
    done = select(Passage.doc_id).where(Passage.model == get_settings().embed_model)
    missing = select(Doc.id).where(Doc.id.not_in(done))
    if doc_ids is not None:
        missing = missing.where(Doc.id.in_(doc_ids))
    ids = list(db.scalars(missing))
    db.commit()
    for doc_id in ids:
        index_document(db, doc_id)
    return len(ids)


def index_after_upload(engine: Engine, org_id: str, doc_id: str) -> None:
    """Background task: the admin doesn't wait for it, and a ticket that comes first does it itself."""
    try:
        with Session(engine) as db:
            limit_to_org(db, org_id)
            index_document(db, doc_id)
    except Exception:
        log.exception("kb_search.index_failed", doc_id=doc_id)


def _by_meaning_and_words(db: Session, org_id: str, doc_ids: list[str], query: str, vector: np.ndarray) -> list[tuple[str, str]]:
    """The closest passages in meaning, then those that share the most words with the query."""
    allowed = (
        select(Doc.title, Passage.content)
        .join(Doc, Doc.id == Passage.doc_id)
        .where(Passage.org_id == org_id, Passage.doc_id.in_(doc_ids), Passage.model == get_settings().embed_model)
    )
    words = re.findall(r"\w+", query.lower())
    if db.get_bind().dialect.name == "postgresql":
        near = Passage.embedding.op("<=>")(literal(vector.tolist(), Passage.embedding.type))
        rows = list(db.execute(allowed.order_by(near).limit(CANDIDATES)))
        if words:
            rows += db.execute(_BY_WORDS, {"org": org_id, "docs": doc_ids, "model": get_settings().embed_model,
                                           "words": list(dict.fromkeys(words)), "limit": CANDIDATES})
        return [(title, content) for title, content in rows]

    everything = list(db.execute(allowed.add_columns(Passage.embedding)))
    if not everything:
        return []
    closeness = np.array([row.embedding for row in everything]) @ vector
    shared = BM25Okapi([re.findall(r"\w+", row.content.lower()) or [""] for row in everything]).get_scores(words)
    best = [*np.argsort(-closeness)[:CANDIDATES], *np.argsort(-shared)[:CANDIDATES]]
    return [(everything[i].title, everything[i].content) for i in best]


def passages_of(org_id: str, doc_ids: list[str], sessions: sessionmaker[Session] | None = None) -> FindPassages:
    """A search in these documents, for HybridRetriever.search."""
    open_session = sessions or models.SessionLocal
    with open_session() as db:
        limit_to_org(db, org_id)
        index_missing(db, doc_ids)

    def find(query: str, vector: np.ndarray) -> list[tuple[str, str]]:
        with open_session() as db:
            limit_to_org(db, org_id)
            rows = _by_meaning_and_words(db, org_id, doc_ids, query, vector)
        unique: dict[str, str] = {}  # both searches find some passages; the first place counts
        for title, content in rows:
            unique.setdefault(content, f"org-kb:{title}")
        return [(source, content) for content, source in unique.items()]

    return find
