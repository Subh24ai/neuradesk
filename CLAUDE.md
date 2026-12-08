# NeuraDesk — Agentic IT/HR Service Platform (upgrading to v2)

## What this is
A production multi-agent system that autonomously resolves enterprise IT/HR
tickets. Employees submit requests (text or screenshot); 4 LangGraph agents
triage, retrieve knowledge, call enterprise APIs, and resolve or escalate.

v2 (in progress) turns this into a **shared core** plus two **domain packs**: Ops (alerts and
tickets → validated fixes) and Vendor-risk. Source of truth: docs/V2_DESIGN.md. Plan and tasks:
docs/V2_ROADMAP.md. Status: PROGRESS.md.

## Session start (every session)
1. Read PROGRESS.md (Status, Blockers, Next 3 tasks) and the relevant task in docs/V2_ROADMAP.md.
2. Work on exactly **one roadmap task per session, on its own branch** (`feat/<task-id-lowercase>-<slug>`, e.g. `feat/p0-s1-smtp-credentials`).
3. Use plan mode, write the tests first, and have the owner review the diff before committing.
4. **Before ending every session, update PROGRESS.md**: task log row (with the pytest count from an actual run), Status, Blockers, Next 3 tasks. Tick the task in V2_ROADMAP.md.

## Session protocol (owner commands)

The owner drives work with short slash commands (.claude/commands/). Follow them exactly.

| Command | Meaning |
|---|---|
| /next [id] | Sync main, pick next task from PROGRESS.md, branch, plan, stop for approval |
| /go [answers] | Plan approved; implement, tests first; stop before commit |
| /pg | Throwaway Postgres on 5433 is up; run Postgres tests |
| /wrap [msg] | Checks, update PROGRESS + roadmap, commit, push, open PR; stop |
| /merged [notes] | PR merged; sync, clean up, then /next |
| /status | Read-only phase dashboard |
| /decide <text> | Record a decision in PROGRESS + docs |

Always stop and ask (never decide alone): deploys, `terraform apply`, deleting cloud resources,
dropping data, rewriting git history on main, changing a design decision, adding paid services,
anything touching .env or real credentials. Never stack branches; one task per branch.
When unsure whether to stop, stop and ask with a recommendation.

## Stack
- Python 3.11, FastAPI, LangGraph, LangChain
- LLM: Groq `openai/gpt-oss-20b` by default; switch with LLM_PROVIDER (groq | anthropic | openai). v2: LiteLLM gateway (ADR-0004)
- FAISS + BM25 + cross-encoder reranking (RAG) today; v2: pgvector for dense; keyword search stays BM25 unless Postgres full-text is proven not worse (ADR-0003, P1-57)
- DSPy for prompt optimization
- LangSmith for tracing
- React (TypeScript) + Vite + Tailwind frontend
- PostgreSQL via SQLAlchemy (SQLite allowed for local dev), Alembic, Docker, GCP Cloud Run (v2: k3s on a GCP VM, ADR-0008)
- pytest + RAGAS for testing and RAG evaluation

## Project structure
neuradesk/
  agents/          # LangGraph nodes: intake, knowledge, action, escalation (v2: moves to packs/ops/)
  api/             # FastAPI routes, auth, websocket
  core/            # Settings, LLM/DSPy factories, injection guard, rate limiter (v2: shared core)
  services/        # Mock enterprise APIs: ITSM, HR, IAM
  rag/             # FAISS index, BM25, reranker, knowledge loader
  dspy_modules/    # DSPy signatures and compiled classifiers
  tracing/         # LangSmith setup and span helpers
  notifications/   # Slack escalation alerts
  storage/         # GCS screenshot upload
  scripts/         # migrate_db (safe schema migration)
  alembic/         # Alembic migration versions
  mcp_server.py    # Read-only MCP stdio server
  tests/           # pytest unit + integration, RAGAS eval suite
  frontend/        # React TypeScript SPA
  infra/           # Dockerfile (docker-compose.yml lives at repo root)
  docs/            # V2_DESIGN, V2_ROADMAP, PRD, ARCHITECTURE, DATA_MODEL, ADRs, ...

## Non-negotiable code rules
- Every function has a type hint and docstring
- Every agent node has a corresponding pytest test
- No hardcoded secrets — use python-dotenv and .env (gitignored)
- All API calls wrapped in try/except with structured error logging
- Destructive actions (access revoke, account lock) require explicit
  confirmation — never auto-execute
- LangSmith tracing on every agent node — no silent execution
- Sub-2s response time target for all resolved tickets
  (not met in any recorded run; measure with tests/load_test.py against a throwaway
  SQLite DB and record the result in PROGRESS.md, never hand-edit numbers)
- **No hand-written numbers.** Every metric, test count or latency in README/BENCHMARKS/docs comes
  from a command that was run, recorded in PROGRESS.md with date, model and commit.
  Retired-model figures are labelled "Historical (retired models)".

## Layering rules (v2, enforced by tests/test_layering.py once G9 lands)
- `core/` never imports `agents/`, `packs/`, `api/`, `worker/` or `mcp_servers/`.
- A pack (`packs/<name>/`) imports only `core/` and itself. Packs never import each other.
- `api/` and `worker/` may import core and packs. MCP servers import only core.
- Nothing in core knows which pack is calling. Domain lists (categories, intents, risk rules)
  live in the pack registry, not in core and not duplicated.
- When moving a module, leave a re-export shim at the old path until all imports have moved.

## Never do without asking the owner first
- Run `terraform apply`, any deploy (`gcloud run deploy`, `helm upgrade` to staging/prod), or delete cloud resources.
- Run `python -m dspy_modules.triage` (it recompiles and overwrites `triage_compiled.json`).
- Run live-LLM evals or load tests that spend the owner's API quota.
- Never read, print or edit `.env` (use `.env.example` for key names).

## Key commands
- Run mock enterprise API: uvicorn services.enterprise_api:app --port 8001
- Migrate DB: python -m scripts.migrate_db
- Run backend: python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000
  (the app never creates tables and refuses to start unless the DB is at Alembic head)
- Run frontend: cd frontend && npm run dev
- Run tests: pytest tests/ -v
- Run RAGAS eval: python tests/eval_rag.py   (live LLM, ask first)
- Run KB coverage eval: python tests/eval_kb_coverage.py   (live LLM, ask first)
- Run load test: python tests/load_test.py   (needs backend + mock API; throwaway SQLite only; broken until G4)
- Build docker: docker-compose up --build   (a one-shot `migrate` service runs before `backend`; image: infra/Dockerfile only)
- Lint: ruff check . && mypy .   (mypy currently fails on config; see docs/V2_ROADMAP.md G1)
- Frontend type check: cd frontend && npx tsc --noEmit

## Always do
- Ask for a plan before writing any code for a new feature
- Write the test file alongside the implementation, not after
- Use the hybrid retrieval interface (`HybridRetriever.search` in rag/retriever.py today,
  core rag interface in v2) for any new knowledge lookup; never build a separate index
- Keep agent state typed with TypedDict — no raw dicts in LangGraph nodes
- Record any conflict between docs/V2_DESIGN.md and the repo in PROGRESS.md → Blockers; don't silently pick one
- Roles are exactly five: member, viewer, operator, approver, admin. Enforce them server-side, never only in the UI
- Schema changes go through Alembic with a working downgrade. P0-M1 (baseline revision) must land before any Phase 1 schema change
- Credentials stored in the database (e.g. org SMTP) are encrypted at rest (P0-S1); never add a plaintext secret column
