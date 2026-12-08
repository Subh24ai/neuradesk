# 0003. pgvector over FAISS; keyword search stays BM25 unless full-text is proven not worse
- Status: Accepted. Dense part: accepted. Keyword part: **conditional** (owner decision 2026-12-08, Phase 0-B).
- Date: 2026-12-08 (amended 2026-12-08)

## Context
Today `rag/retriever.py:42` (`HybridRetriever`) holds a FAISS index and a rank-bm25 index in process
over the bundled corpus, and builds per-ticket indexes over org documents loaded from
`org_knowledge_docs` (`api/main.py:726`). This has no tenancy at the index level, gets rebuilt per process,
and needs a reload loop (`api/main.py:160`). V2_DESIGN.md §5 picks PostgreSQL 16 + pgvector, keeps the
cross-encoder rerank, and allows FAISS as an offline fallback behind the same interface. CLAUDE.md
requires new lookups to use the hybrid retriever, so retrieval quality must not regress silently.

## Decision
1. **Dense retrieval moves to pgvector.** Chunks live in `chunks` with `embedding vector(dim)` (HNSW) and are filtered by `org_id` in SQL (DATA_MODEL.md §1b). FAISS stays as the offline/test backend behind the same interface.
2. **The `HybridRetriever.search` contract** (`rag/retriever.py:126`) becomes the core retriever interface. Every backend implements it; callers never pick a store directly.
3. **Keyword search stays BM25** (rank-bm25) behind that interface by default.
   **Postgres full-text** (`tsvector` + `ts_rank_cd`, GIN index) is implemented as an alternative lexical stage and **becomes the default only if the retrieval eval (P1-57) shows it is not worse** than BM25 on the same corpus and questions. Otherwise BM25 stays, and the result is recorded here.
4. The cross-encoder rerank (`rag/retriever.py:165`) and the score thresholds in `core/config.py` (`rag_score_threshold`, `rag_verify_floor`) don't change, so a lexical-stage swap doesn't change answer-or-escalate behaviour.
5. Migration plan: DATA_MODEL.md §5a (backfill, shadow mode, then flip).

### "Not worse" — measured by P1-57
- Same questions for both lexical stages: the `tests/eval_kb_coverage.py` sets (answerable and unanswerable) plus a keyword-heavy set (exact tool names, error codes).
- Metrics: recall@10 of the first-stage candidates (before rerank), final top-3 hit rate, and the KB coverage exit rule (0 wrong answers, ≥ 80% answerable answered).
- Rule: full-text is adopted only if final top-3 hit rate and KB coverage are ≥ BM25's, and recall@10 drops by no more than 2 percentage points. Results go to PROGRESS.md → Metrics with model and commit.

## Consequences
- Tenancy, backups and retention deletes follow the database for dense vectors.
- While BM25 stays, the lexical index is still built in process per org (cached), so the reload/caching code remains until the switch.
- CLAUDE.md rule: "use the hybrid retriever interface" (no direct FAISS, BM25 or SQL search in new code).

## Alternatives considered
- **Keep FAISS + rank-bm25.** Rejected for dense: in-process, no tenancy.
- **Switch keyword search to full-text unconditionally.** Rejected (owner): unproven on this corpus.
- **Managed vector DB (Pinecone, Weaviate, Qdrant).** Rejected: another service and bill; data split from Postgres.

## Follow-up tasks
P1-23 … P1-26 (pgvector), P1-57 (BM25 vs full-text retrieval eval). All are in V2_ROADMAP.md Phase 1.5 / backlog.
