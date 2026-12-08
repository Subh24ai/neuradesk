# NeuraDesk v2 — Progress

> Read this first every session (CLAUDE.md). Update it before ending every session.
> Plan and task definitions: [docs/V2_ROADMAP.md](docs/V2_ROADMAP.md). Design: [docs/V2_DESIGN.md](docs/V2_DESIGN.md).

## Status

| | |
|---|---|
| Current phase | **Phase 0 — audit and foundation** |
| Current task | **P0-M1** done on branch `feat/p0-m1-alembic-baseline` (stacked on `chore/v2-docs`), waiting for the owner's "commit". P0-A, P0-B, P0-C6 committed in `6a5786c`. |
| Last updated | 2026-12-08 (P0-M1), working tree on `6a5786c`, not yet committed |

## Phase board

```mermaid
flowchart LR
  P0[Phase 0<br/>audit + foundation<br/>IN PROGRESS] --> P1[Phase 1<br/>core + Ops pack, local]
  P1 --> P2[Phase 2<br/>production]
  P2 --> P3[Phase 3<br/>Vendor-risk pack]
  P3 --> P4[Phase 4<br/>run it]
```

| Phase | Gate criteria (V2_DESIGN.md §9) | Status |
|---|---|---|
| 0 Audit and foundation | `make dev` and `make test` work on a clean clone; every doc number comes from a command; live demo fixed or taken down | In progress: audit + design docs done |
| 1 Core + Ops pack (local) | 5 chaos scenarios resolved end to end locally, each opening and closing a real ServiceNow PDI incident; eval suite above threshold | Not started. Re-scoped to 21 MVP tasks (≈ 9.75 d); LATER tasks in Phase 1.5 |
| 2 Production | Live; a deploy rolled back once on purpose; first entries in `docs/INCIDENTS.md`; Ansible and PowerShell executors in use; Postgres checkpointer in place (approvals survive restart) | Not started |
| 3 Vendor-risk pack | 10 real vendor document sets assessed; reviewer override rate tracked | Not started |
| 4 Run it | Ongoing: users, dashboards, incidents logged, cost tuned | Not started |

## Task log

| Date | Task ID | What changed | Tests (pytest) | Commit |
|---|---|---|---|---|
| 2026-12-08 | P0-M1 | Baseline Alembic revision `0a0b0c0d0e0f` creates the 6 core tables in their pre-`98496fd33522` shape and becomes the chain root (`98496…` now revises it). `f6a7b8c9d0e1` uses `batch_alter_table` (it failed on SQLite). `alembic/env.py` accepts a caller-supplied connection and keeps existing loggers. `scripts/migrate_db.py`: empty DB → `alembic upgrade head` (no more `create_all` + stamp); unversioned DB still stamped. New `tests/test_migrations.py`. `docs/DATA_MODEL.md` §1c updated. B19 fixed: new `core/db_url.py` masks DB URLs in `alembic/env.py` and the startup log; `tests/test_db_url.py`. Roadmap: G13, P0-M2 added; P0-C6 ticked. Postgres run (throwaway `postgres:16` on :5433) found `invites_code_key` drift from `c3d4e5f6a7b8`: fixed in `c3d4…` and dropped by new head `n4h5i6j7k8l9`; test now also compares unique constraints. CLI round trip on Postgres: upgrade → downgrade (only `alembic_version`) → upgrade = `n4h5i6j7k8l9` | 409 passed with `TEST_POSTGRES_URL` set (69.18 s); 406 passed, 3 skipped without (69.47 s) | pending owner "commit" on `feat/p0-m1-alembic-baseline` |
| 2026-12-08 | Audit | `docs/V2_ROADMAP.md` first version: current-state map, number check, groundwork tasks G1–G12 | 393 passed | `6a5786c` |
| 2026-12-08 | P0-B | Decisions recorded (below). `.gitignore`: `CLAUDE.md` tracked; `.env`, `.env.*` (except `.env.example`) and `.claude/settings.local.json` ignored; `NEURADESK_NOTES.md` ignored. Added MIT `LICENSE`. README: relevance-gate claim removed. V2_DESIGN.md amended (5 roles, conditional keyword search, k3s). ADR-0003 rewritten as conditional. New tasks P0-S1, P1-37a, P1-56, P1-57. Phase 1 re-scoped (21 MVP / 38 LATER). Public-repo scrub: personal planning framing and a private link removed from the docs. No code changed. | not re-run (docs only; last run 393 passed) | `6a5786c` (with P0-A and P0-C6; GIF removal in `889f16b`) |
| 2026-12-08 | P0-A | Docs only. New: `docs/PRD.md`, `docs/DATA_MODEL.md`, `docs/TECH_STACK.md`, `docs/adr/0001–0010` + index, `docs/USER_WORKFLOWS.md`, `docs/API.md`, `docs/DEV_WORKFLOW.md`, `docs/INFRA.md`, `docs/GOVERNANCE.md`, `docs/THREAT_MODEL.md`, `docs/EVALS.md`, `PROGRESS.md`. Rewritten: `docs/ARCHITECTURE.md`, `docs/V2_ROADMAP.md` (gap table, core-vs-pack, Phase 0/1 tasks), `CLAUDE.md` (gitignored, see B2). No code changed. | 393 passed, 11 warnings, 67.19 s | `6a5786c` |

## Decisions

| Date | Decision | ADR / source |
|---|---|---|
| 2026-12-08 | Shared core + domain packs in one monorepo | [ADR-0001](docs/adr/0001-core-and-packs-monorepo.md) |
| 2026-12-08 | Keep React + Vite, not Next.js | [ADR-0002](docs/adr/0002-keep-react-vite.md) |
| 2026-12-08 | pgvector + Postgres full-text replace FAISS + rank-bm25 (FAISS stays as offline fallback) | [ADR-0003](docs/adr/0003-pgvector-over-faiss.md), see B7 |
| 2026-12-08 | LiteLLM gateway for Groq + Claude | [ADR-0004](docs/adr/0004-litellm-gateway.md) |
| 2026-12-08 | Keep LangSmith; add OpenTelemetry → Grafana | [ADR-0005](docs/adr/0005-keep-langsmith.md) |
| 2026-12-08 | Redis Streams event bus, `nd:events:*` + `nd:dlq` | [ADR-0006](docs/adr/0006-redis-streams-events.md) |
| 2026-12-08 | ServiceNow PDI for ITSM/CMDB; mocks remain for tests | [ADR-0007](docs/adr/0007-servicenow-pdi.md) |
| 2026-12-08 | **k3s on a single GCP VM** (GKE Autopilot = upgrade path) — owner decision | [ADR-0008](docs/adr/0008-k3s-on-gcp-vm.md) |
| 2026-12-08 | Hash-chained audit table in Postgres | [ADR-0009](docs/adr/0009-hash-chained-audit-postgres.md) |
| 2026-12-08 | Neo4j for the vendor graph | [ADR-0010](docs/adr/0010-neo4j-vendor-graph.md) |
| 2026-12-08 | **Five roles**: keep `member` (employee/requester) + `viewer`, `operator`, `approver`, `admin`. Deviates from design's "4 roles" — owner decision | USER_WORKFLOWS.md §1 |
| 2026-12-08 | Phase 0 = G1–G12 + docs + cleanup + live-demo fix or takedown | owner answer 2 |
| 2026-12-08 | Re-measure LLM numbers later with owner's key; old numbers → "Historical (retired models)" | owner answer 3 |
| 2026-12-08 | Test-count badge generated by CI; no hand-written counts | owner answer 4 |
| 2026-12-08 | `load_test.py` only against throwaway local SQLite | owner answer 5 |
| 2026-12-08 | 126/128 API and 21/22 browser checks are historical; Playwright e2e in Phase 1 | owner answer 6 |
| 2026-12-08 | Remove root `Dockerfile` and root `migrate_*.py`; untrack `memory/` (Phase 0 cleanup) | owner answer 7 |
| 2026-12-08 | Private prep notes (`NEURADESK_NOTES.md` and one other file) stay outside the public repo and are kept accurate | owner answer 8 |
| 2026-12-08 | Fix or take down the Cloud Run demo in Phase 0 | owner answer 9 |
| 2026-12-08 | Remove "CI enforces answer relevance" claim now; add relevancy gate only after relevancy improves | owner answer 10 |
| 2026-12-08 | Local Kubernetes for the Phase 1 sandbox: k3d (proposal; confirm at P1-32) | V2_ROADMAP.md Phase 1 |
| 2026-12-08 | Track `CLAUDE.md` in git; `.env`, `.env.*` (except `.env.example`) and `.claude/settings.local.json` stay ignored | owner, Phase 0-B (P0-C6) |
| 2026-12-08 | P0-M1 approved: baseline Alembic migration from current models; existing DBs get stamped. Must land before any Phase 1 schema change | owner, Phase 0-B; V2_ROADMAP.md P0-M1 |
| 2026-12-08 | Add MIT `LICENSE` (copyright Subhash Gupta, 2026) | owner, Phase 0-B |
| 2026-12-08 | Roles = 5 (member, viewer, operator, approver, admin); V2_DESIGN.md amended | owner, Phase 0-B; V2_DESIGN.md §5, §7 |
| 2026-12-08 | Keyword search stays BM25 behind the retriever interface; switch to Postgres full-text only if the retrieval eval (P1-57) is not worse | [ADR-0003](docs/adr/0003-pgvector-over-faiss.md) (amended) |
| 2026-12-08 | New P0-S1 (high priority): SMTP credentials encrypted at rest with a key from env / Secret Manager, plus a migration | owner, Phase 0-B; V2_ROADMAP.md P0-S1 |
| 2026-12-08 | Makefile is Phase 0 (P0-C7); Vitest and shadcn/ui are Phase 1 (P1-44, now Phase 1.5) | owner, Phase 0-B |
| 2026-12-08 | README "CI enforces answer relevance" claim removed now (part of P0-C4) | owner, Phase 0-B |
| 2026-12-08 | Phase 1 re-scoped: 21 MVP tasks to the gate (≈ 9.75 d); 38 LATER tasks in "Phase 1.5 / backlog". MVP defers pgvector, hash-chained audit, LiteLLM, versioned prompts, 5-role API, full ServiceNow (CMDB/changes), Ansible/pwsh executors, Postgres checkpointer, Vitest/shadcn, Playwright, CI eval gate | V2_ROADMAP.md §5; V2_DESIGN.md §9 amended |
| 2026-12-08 | B16 closed: P1-37a (minimal ServiceNow MCP server: create, update, resolve incident against a PDI; mocks for tests; credentials from env) joins the MVP; the incident graph opens and closes a real incident | owner, Phase 0-B; [ADR-0007](docs/adr/0007-servicenow-pdi.md) follow-up; V2_DESIGN.md §9 |
| 2026-12-08 | Ansible and PowerShell executors stay in Phase 1.5, but the Phase 2 gate requires them | owner, Phase 0-B; V2_DESIGN.md §9; V2_ROADMAP.md M2.7 |
| 2026-12-08 | Phase 2 gate adds: Postgres checkpointer replaces in-memory (approvals survive restart) | owner, Phase 0-B; V2_DESIGN.md §9; V2_ROADMAP.md M2.8 |
| 2026-12-08 | B18: app startup stops creating tables; deploy runs `alembic upgrade head` (P0-M2, after P0-D1) | owner, P0-M1 review; V2_ROADMAP.md P0-M2 |
| 2026-12-08 | CI runs the migration tests against a Postgres service container (G13) | owner, P0-M1 review; V2_ROADMAP.md G13 |
| 2026-12-08 | `invites_code_key` drift: fix `c3d4e5f6a7b8` for fresh DBs and add head revision `n4h5i6j7k8l9` that drops the constraint where it exists (no-op downgrade). Existing Postgres DBs (e.g. local compose `neuradesk-db-1`, any deployed DB) lose it at their next `upgrade head` | P0-M1 Postgres run (owner asked to fix failures); DATA_MODEL.md §1c |
| 2026-12-08 | Public repo: docs describe product goals only; no personal planning framing and no private links | owner, Phase 0-B |

## Blockers / open questions

Conflicts between V2_DESIGN.md, the brief and the repo. None were silently resolved.

| ID | Conflict / question | Impact | Proposed resolution | Owner |
|---|---|---|---|---|
| B1 | ✅ Resolved: design committed in `6a5786c`. Was: the brief says `docs/V2_DESIGN.md` is committed, but `git status` shows it **untracked** (as is `docs/V2_ROADMAP.md`) | Design isn't in history | P0-C6 commits it | owner |
| B2 | ✅ Resolved Phase 0-B: `.gitignore` updated, commit pending. Was: **`CLAUDE.md` is listed in `.gitignore`**, so the Phase 0-A edits aren't in git; the design layout expects it tracked | Agent rules not shared or versioned | P0-C6: drop the `.gitignore` line, commit | owner |
| B3 | ✅ Resolved Phase 0-B (README edited). Was: removing the "CI enforces answer relevance" claim needs a README edit, outside Phase 0-A's write scope | False claim still public | P0-C4 (first README task) | Claude, next session |
| B4 | ✅ Resolved Phase 0-B (MIT `LICENSE` added). Was: README badge claims an MIT licence; no `LICENSE` file exists; the design layout expects one | Licensing unclear | Owner confirms MIT → add file in P0-C4, or drop the badge | owner |
| B5 | ✅ Resolved Phase 0-B (design amended to 5 roles). Was: design lists 4 roles; owner chose 5 (`member` kept) | Design §5/§7 text says "4 roles" | Keep 5; amend V2_DESIGN.md wording or add an ADR | owner |
| B6 | ✅ Resolved by P0-M1 (baseline revision `0a0b0c0d0e0f`). Was: approved: P0-M1 scheduled before any Phase 1 schema change. Alembic chain doesn't create `organizations`, `org_configs`, `users`, `tickets`, `org_knowledge_docs`, `ticket_comments` (initial revision only adds indexes); `scripts/migrate_db.py` covers this with `create_all` + stamp. Conflicts with "reversible Alembic migrations" (design §6) | `alembic upgrade head` can't build an empty DB | P0-M1 baseline revision | Claude |
| B7 | ✅ Resolved Phase 0-B (ADR-0003 conditional, P1-57). Was: design: BM25-style search via Postgres full-text. Old CLAUDE.md: "use FAISS + BM25 pattern from rag/retriever.py". CLAUDE.md now says "use the hybrid retriever interface" | Retrieval quality could change | Owner sign-off on ADR-0003 lexical part; shadow-mode comparison before the switch | owner |
| B8 | Scheduled: P0-C7 (Phase 0). Design's Phase 0 gate needs `make dev` / `make test`; no Makefile exists | Gate can't be checked | P0-C7 | Claude |
| B9 | Scheduled: Phase 1 (P1-44, Phase 1.5). Design lists Vitest + shadcn/ui; `frontend/package.json` has neither, and there are no frontend tests | Testing standard not met | P1-44 | Claude |
| B10 | Scheduled: **P0-S1 (high priority)**. `org_configs.smtp_pass` is stored in plaintext (`api/models.py:73`) vs the secrets standard (design §6). No code reads or writes it today (mail uses `SMTP_*` env vars) | Secret at rest in DB | P0-S1: encrypt at rest + migration | Claude |
| B11 | Design says the existing MCP server "becomes `knowledge`"; it's `mcp_server.py` at the root and imports `api.models` | Layering | P1-28 | Claude |
| B12 | Live Cloud Run demo reported returning 500/503 (private notes, 3 Dec 2026); current state not verified this session | Broken public link | P0-D1 check → P0-D2 fix or take down | owner deploys |
| B13 | `mypy .` fails before checking anything (duplicate module `test_api`), but CLAUDE.md lists it as the lint command | Lint not enforceable | G1 | Claude |
| B14 | V2_DESIGN.md §2 puts the shared core in `core/`, where `core/` already exists with v1 modules (`config`, `llm`, `security`) | Compatible, but core must stop depending on agents/api | G9, G10 | Claude |
| B16 | ✅ Closed as a decision (Phase 0-B): P1-37a minimal ServiceNow in the MVP; Ansible/PowerShell in Phase 1.5 and required by the Phase 2 gate; V2_DESIGN.md §9 amended. Was: Phase 1 MVP deferred ServiceNow, Ansible and PowerShell | — | — | — |
| B17 | No secret scanner installed (gitleaks, trufflehog and detect-secrets not found); the Phase 0-B secret check was a manual grep | Weaker check | Install gitleaks; add it to pre-commit and CI (P1-55) | owner |
| B18 | ✅ Closed as a decision (2026-12-08): new task **P0-M2** (startup no longer creates tables; deploy runs `alembic upgrade head`), scheduled after P0-D1 because the current Cloud Run deploy may rely on `create_all`. Was: the app runs `Base.metadata.create_all` at startup (`api/main.py:231`), so there are two ways to build a schema | — | P0-M2 | — |
| B19 | ✅ Resolved in P0-M1: `alembic/env.py` printed the first 40 characters of `DATABASE_URL` (user and part of the password for Postgres). It now prints `core.db_url.mask_db_url` output (`postgresql://***@host:port/db`, query dropped); the app startup log (`api/main.py:240,242`) uses the same helper. `tests/test_db_url.py` checks the password never appears in Alembic's output | — | — | — |
| B15 | The two private notes files are **no longer in the repo root** at the end of Phase 0-A (present at the start of the audit; not removed by this session). They were likely moved by the owner per answer 8 | P0-C5 may already be done; the docs still need to stay accurate | Owner confirms the new location; P0-C5 then only adds `NEURADESK_NOTES.md` to `.gitignore` | owner |

## Metrics snapshot

Only values produced by a command are listed. Everything else is "not re-measured" until G6.

| Metric | Value | Command | Date | Model | Commit |
|---|---|---|---|---|---|
| Backend tests | 406 passed, 3 skipped (Postgres-only migration tests), 0 failed | `pytest tests/ -q -p no:warnings` | 2026-12-08 | n/a (offline) | `6a5786c` + P0-M1 working tree |
| Test suite runtime | 69.47 s | `pytest tests/ -q -p no:warnings` | 2026-12-08 | n/a | `6a5786c` + P0-M1 working tree |
| Backend tests incl. Postgres migrations | 409 passed, 0 skipped, 0 failed | `TEST_POSTGRES_URL=… pytest tests/ -q -p no:warnings` (throwaway `postgres:16`) | 2026-12-08 | n/a (offline) | `6a5786c` + P0-M1 working tree |
| Alembic round trip (empty SQLite) | upgrade head → downgrade base (only `alembic_version` left) → upgrade head = `n4h5i6j7k8l9` | `alembic upgrade head && alembic downgrade base && alembic upgrade head` (scratch `DATABASE_URL`) | 2026-12-08 | n/a | `6a5786c` + P0-M1 working tree |
| Alembic round trip (empty Postgres 16) | upgrade head → downgrade base (only `alembic_version` left) → upgrade head = `n4h5i6j7k8l9`, twice | same, `DATABASE_URL` = throwaway container | 2026-12-08 | n/a | `6a5786c` + P0-M1 working tree |
| Tests collected | 393 | `pytest tests/ --collect-only -q` | 2026-12-08 | n/a | `1bcb516` |
| Ruff | 0 findings | `ruff check .` | 2026-12-08 | n/a | `6a5786c` + P0-M1 working tree |
| mypy | not runnable (config error) | `mypy .` | 2026-12-08 | n/a | `1bcb516` |
| Injection patterns | 10 | `grep -c "re.compile" core/security.py` (patterns block) | 2026-12-08 | n/a | `1bcb516` |
| Sample corpus | 10 docs, 50 chunks | `python -c "from rag.loader import load_documents as l; d=l(); print(len({x['source'] for x in d}), len(d))"` | 2026-12-08 | n/a | `1bcb516` |
| Triage accuracy (27 val) | not re-measured | `python -m dspy_modules.triage --eval-only` (after G5) | — | — | — |
| RAGAS faithfulness / relevancy | not re-measured | `python tests/eval_rag.py` | — | — | — |
| KB answer-or-escalate | not re-measured | `python tests/eval_kb_coverage.py` | — | — | — |
| Latency P50 / P95 | not re-measured (load test broken, G4) | `python tests/load_test.py` (throwaway SQLite) | — | — | — |

Historical values from retired models (DSPy 92.6% → 96.3%, RAGAS 1.000 / 0.439, P50 4.28 s / P95 4.71 s,
100/100, 27/27 on `openai/gpt-oss-20b`, 126/128 + 21/22 e2e) are recorded in BENCHMARKS.md / README. G7 moves
them under "Historical (retired models)". They are not current.

## Next 3 tasks

(After the owner's "commit" closes P0-M1 on `feat/p0-m1-alembic-baseline`.)

1. **P0-S1** (high priority) — Encrypt `org_configs` SMTP credentials at rest (`FIELD_ENCRYPTION_KEY`, Fernet `TypeDecorator`, data migration with downgrade). P0-M1 has landed, so the migration can be tested on an empty DB with `tests/test_migrations.py` helpers.
2. **P0-D1** — Check the live Cloud Run demo with read-only curls and owner-provided logs; then P0-D2 fixes it or takes it down. No code.
3. **G1** — Make `mypy .` runnable (duplicate module `test_api`), so the lint command in CLAUDE.md works.

Then: P0-M2 (after P0-D1) → G13 → G3 → P0-C7 (Makefile) on the way to the Phase 0 gate.
