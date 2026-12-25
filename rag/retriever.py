"""Hybrid search by meaning and by words, with cross-encoder reranking.

An organisation's own documents are stored and searched in the database
(api/kb_search.py); only the bundled samples are held in memory here.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable

import numpy as np
import structlog
from rank_bm25 import BM25Okapi
from sentence_transformers import CrossEncoder, SentenceTransformer

from agents.state import RetrievedChunk
from core.config import get_settings
from rag.loader import Document, load_documents

_cfg = get_settings()

log = structlog.get_logger(__name__)

_EMBED_MODEL: str = _cfg.embed_model
_CROSS_ENCODER_MODEL: str = _cfg.cross_encoder_model
# Candidates drawn from each retrieval stage before reranking.
_STAGE_CANDIDATES: int = _cfg.rag_stage_candidates
# Reciprocal rank fusion: the higher, the less the first places count.
_RANK_DAMPING: int = 10


class HybridRetriever:
    """Finds the passages that answer a question.

    1. By meaning — the vectors nearest to the question's.
    2. By words   — BM25, or the database's own keyword search.
    3. Reranking  — a cross-encoder scores the candidates of both; the top_k are returned.
    """

    def __init__(self, documents: list[Document]) -> None:
        """Load the models and prepare the bundled sample documents.

        Raises:
            ValueError: If documents is empty.
        """
        if not documents:
            raise ValueError("Cannot build a retriever from an empty document list.")
        self._embedder: SentenceTransformer = SentenceTransformer(_EMBED_MODEL)
        self._cross_encoder: CrossEncoder = CrossEncoder(_CROSS_ENCODER_MODEL)
        self._documents = list(documents)
        self._texts = [d["content"] for d in self._documents]
        self._vectors: np.ndarray = self.embed(self._texts)
        self._bm25 = BM25Okapi([t.lower().split() for t in self._texts])
        log.info("retriever.build_done", num_docs=len(self._documents))

    def search(
        self,
        query: str,
        top_k: int = 3,
        org_passages: Callable[[str, np.ndarray], list[tuple[str, str]]] | None = None,
    ) -> list[RetrievedChunk]:
        """Return the top_k most relevant passages for a ticket.

        Source precedence (organisations upload their own policies):

        1. **Org documents are authoritative.** If the best org passage clears
           ``rag_score_threshold``, ONLY org passages are returned — never mixed
           with bundled sample text, which could contradict the org's policy.
        2. Org has docs but none are relevant → return the (sub-threshold) org
           passages so the caller escalates, unless ``kb_sample_fallback`` is on.
        3. Org has no docs (or fallback is on) → search the bundled sample KB
           (``samples_allowed``: demo mode only).

        Args:
            query: Free-text search query from the ticket or agent.
            top_k: Maximum number of passages to return.
            org_passages: Finds candidates in the org's own documents (see
                api/kb_search.passages_of). Supplied per call, so one org's
                documents can never surface for another org.

        Returns:
            RetrievedChunk dicts sorted by cross-encoder score, descending.
        """
        if org_passages is not None:
            candidates = org_passages(query, self.embed([query])[0])
            org_ranked = self._rerank(query, candidates, top_k, best_first=True)
            log.info("retriever.org_search_done", passages=len(candidates), top_k=top_k)
            if org_ranked and org_ranked[0]["score"] >= _cfg.rag_score_threshold:
                return org_ranked
            if not _cfg.kb_sample_fallback:
                return org_ranked
        if not _cfg.samples_allowed:
            return []
        return self._search_global(query, top_k)

    def embed(self, texts: list[str]) -> np.ndarray:
        """Vectors of length 1, so that their product is the cosine similarity."""
        vectors: np.ndarray = self._embedder.encode(
            texts, show_progress_bar=False, convert_to_numpy=True, normalize_embeddings=True
        ).astype(np.float32)
        return vectors

    def _rerank(
        self, query: str, candidates: list[tuple[str, str]], top_k: int, *, best_first: bool = False
    ) -> list[RetrievedChunk]:
        """Cross-encoder score (source, content) candidates and return the top_k.

        With ``best_first`` the candidates come sorted by meaning, and both orders count
        when choosing: the cross-encoder is good at exact questions, the embeddings at
        questions in other words. The result is always sorted by cross-encoder score.
        """
        if not candidates:
            return []
        ce_scores: list[float] = self._cross_encoder.predict(
            [(query, content) for _, content in candidates]
        ).tolist()
        ranked = sorted(zip(candidates, ce_scores, strict=False), key=lambda x: x[1], reverse=True)
        if best_first:
            place = {candidate: i for i, candidate in enumerate(candidates)}
            fused = {c: 1 / (_RANK_DAMPING + i) + 1 / (_RANK_DAMPING + place[c]) for i, (c, _) in enumerate(ranked)}
            chosen = set(sorted(fused, key=lambda c: fused[c], reverse=True)[:top_k])
            ranked = [r for r in ranked if r[0] in chosen]
        return [
            {"source": source, "content": content, "score": float(score)}
            for (source, content), score in ranked[:top_k]
        ]

    def _search_global(self, query: str, top_k: int) -> list[RetrievedChunk]:
        """Search the bundled samples by meaning and by words, then cross-encoder rerank."""
        n_docs = len(self._documents)
        stage_k = min(_STAGE_CANDIDATES, n_docs)

        # ── 1. Dense candidates ──────────────────────────────────────────────
        closeness: np.ndarray = self._vectors @ self.embed([query])[0]
        dense_set: set[int] = set(int(i) for i in np.argsort(closeness)[::-1][:stage_k])

        # ── 2. Sparse candidates ─────────────────────────────────────────────
        bm25_scores: np.ndarray = self._bm25.get_scores(query.lower().split())
        sparse_set: set[int] = set(
            int(i) for i in np.argsort(bm25_scores)[::-1][:stage_k]
        )

        # ── 3. Deduplicate union by content hash ─────────────────────────────
        candidate_idxs: list[int] = []
        seen: set[str] = set()
        for idx in dense_set | sparse_set:
            h = hashlib.md5(self._texts[idx].encode()).hexdigest()
            if h not in seen:
                seen.add(h)
                candidate_idxs.append(idx)

        # ── 4. Cross-encoder reranking over the candidate pool ───────────────
        candidates: list[tuple[str, str]] = [
            (self._documents[idx]["source"], self._texts[idx])
            for idx in candidate_idxs
        ]
        results = self._rerank(query, candidates, top_k)

        log.info(
            "retriever.retrieve_done",
            query_preview=query[:80],
            num_candidates=len(candidates),
            top_k=top_k,
        )
        return results

    @classmethod
    def get(cls) -> HybridRetriever:
        """Return the module-level singleton, initialising it on first call."""
        return get_retriever()


# ── Module-level singleton ────────────────────────────────────────────────────

_retriever: HybridRetriever | None = None
_init_lock: threading.Lock = threading.Lock()


def get_retriever() -> HybridRetriever:
    """Return the module-level HybridRetriever singleton, building it on first call.

    The index is built once per process from rag/data/*.md documents.
    Subsequent calls return the cached instance. Thread-safe via double-checked locking.
    """
    global _retriever
    if _retriever is None:
        with _init_lock:
            if _retriever is None:
                docs = load_documents()
                _retriever = HybridRetriever(docs)
    return _retriever
