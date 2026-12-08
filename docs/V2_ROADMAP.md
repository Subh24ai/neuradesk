# NeuraDesk v2 Roadmap

> First written 2026-12-08 (audit), updated the same day in Phase 0-A against [V2_DESIGN.md](V2_DESIGN.md).
> Evidence is cited against commit `1bcb516`. Live status and measured numbers: [../PROGRESS.md](../PROGRESS.md).
> Owner decisions on the audit's open questions are recorded in PROGRESS.md → Decisions.
> Phase 0-B (2026-12-08): decisions recorded, docs prepared for commit on `chore/v2-docs` (P0-C6), Phase 1 re-scoped to 21 MVP tasks (P1-37a added by the B16 decision).

| Section | Status |
|---|---|
| 1. Current-state map | Done |
| 2. Gap table vs V2_DESIGN.md | Done |
| 3. Reuse plan: core-vs-pack assignment + refactors first | Done |
| 4. Number consistency check | Done, owner decisions applied |
| 5. Phase 0 and Phase 1 tasks; Phases 2–4 milestones | Done; Phase 1 re-scoped in Phase 0-B (MVP / Phase 1.5) |
| 6. CLAUDE.md changes | Applied to CLAUDE.md in Phase 0-A (see the file) |
| 7. Open questions | Answered; remaining ones in PROGRESS.md → Blockers |

---

## 1. Current-state map

| Folder / file | What it does today | Key files |
|---|---|---|
| `agents/` | LangGraph graph: intake → knowledge → action → (escalation). Typed `TicketState`; every node `@traceable` | `state.py`, `graph.py`, `intake_node.py`, `knowledge_node.py`, `action_node.py`, `escalation_node.py` |
| `api/` | FastAPI: auth/OTP/sessions, tickets, WebSocket, in-process ticket worker, admin (KB, comments, invites, SSE), orgs, A2A, SMTP email, SQLAlchemy models | `main.py`, `auth.py`, `admin.py`, `models.py`, `a2a.py`, `org.py`, `email.py` |
| `core/` | Settings, LLM provider switch, DSPy config, injection guard (10 patterns), rate limiter | `config.py`, `llm.py`, `dspy_config.py`, `security.py`, `ratelimit.py` |
| `memory/` | **Not code.** Old assistant notes; gitignored but still tracked (removed from the index in P0-C3) | `*.md` |
| `rag/` | Hybrid FAISS + BM25 + cross-encoder retriever, chunker, 10 sample policy docs | `retriever.py`, `loader.py`, `data/*.md` |
| `dspy_modules/` | DSPy triage (9 categories), 105 labelled examples, compiled program | `triage.py`, `training_data.py`, `triage_compiled.json` |
| `services/` | Mock ITSM/HR/IAM API (port 8001), JSON-lines audit log | `enterprise_api.py`, `iam_api.py`, `audit_log.py` |
| `notifications/` | Slack escalation alert | `slack.py` |
| `storage/` | Optional GCS screenshot upload | `gcs.py` |
| `scripts/` | Safe DB migration (empty DB → `alembic upgrade head`; unversioned DB → stamp) | `migrate_db.py` |
| `tracing/` | LangSmith helpers | `langsmith.py` |
| `tests/` | 19 pytest files (hermetic) + 3 live scripts (RAGAS, KB coverage, load) | `test_*.py`, `eval_rag.py`, `eval_kb_coverage.py`, `load_test.py` |
| `frontend/` | React 18 + Vite + TS + Tailwind SPA, no router, no tests | `src/App.tsx`, `src/components/*.tsx` |
| `infra/` | Multi-stage Dockerfile + migrating entrypoint (root copy removed in P0-M2) | `infra/Dockerfile` |
| `mcp_server.py` | Read-only MCP stdio server (4 tools) | — |
| Other | 14 Alembic revisions, CI (pytest + ruff), docker-compose (db, backend, enterprise-api, frontend), legacy root `migrate_*.py`, sample KB | `alembic/`, `.github/workflows/ci.yml`, `docker-compose.yml` |

---

## 2. Gap table vs V2_DESIGN.md

EXISTS = does what the design asks. PARTIAL = something real exists but falls short (the gap is named).
MISSING = "not found" after searching the repo.

### 2a. Shared core (design §1, §2)

| Component | Status | Evidence | Gap |
|---|---|---|---|
| Orchestrator (LangGraph agents) | PARTIAL | `agents/graph.py:81` | One hardcoded ticket graph; no pack abstraction |
| Pack registry | MISSING | Domain hardcoded in 6+ places (§3b) | Registry + Protocols (ARCHITECTURE.md §4) |
| MCP tool registry | PARTIAL | `mcp_server.py:95-184` | One read-only server; no registry, allow-list or executor |
| RAG | PARTIAL | `rag/retriever.py:42` | FAISS/rank-bm25 in process; not pgvector |
| Knowledge graph | MISSING | not found | Neo4j (Phase 3) |
| Memory: short-term | PARTIAL | `agents/graph.py:47` | Checkpointer optional and off by default |
| Memory: episodic | MISSING | not found | `incidents` + episode chunks |
| Memory: semantic (KB) | EXISTS | `rag/retriever.py:126`, org docs `api/main.py:726` | Moves to pgvector |
| LLM gateway | PARTIAL | `core/llm.py`, `core/dspy_config.py` | No routing, fallback, cache or cost |
| Guardrails (policy, risk, scopes) | PARTIAL | `agents/action_node.py:23`, `:474`, `:490`, `:532`; `core/security.py:17` | No risk scoring engine, scopes or deny-list |
| Human approval (pause/approve/edit) | PARTIAL | `api/main.py:596`, `:640` | Requester confirms only; no approver role, no edit, no approval record |
| Executor (Ansible, pwsh, k8s) | MISSING | not found | MCP servers + executor |
| Audit (hash chain) | PARTIAL | `services/audit_log.py:106` | File, not a chain; not in UI |
| Evals CI gate | PARTIAL | `tests/eval_rag.py:30`, `.github/workflows/ci.yml` | Gate condition never true (F6); no golden sets |
| API | EXISTS | `api/main.py` | — |
| Event bus (Redis Streams) | MISSING | DB polling `api/main.py:192` | ADR-0006 |
| Background worker | PARTIAL | in-process loops `api/main.py:109-226` | Separate `worker/` consuming streams |

### 2b. Ops pack — Flow 1 (design §3)

| Step | Status | Evidence | Gap |
|---|---|---|---|
| 1 Trigger: chaos button / alert | MISSING | not found | `sandbox/`, Prometheus rules, webhook |
| 1 Trigger: employee ticket | EXISTS | `api/main.py:511` | Publish to stream |
| 2 Event bus | MISSING | — | Redis Streams |
| 3 ServiceNow incident + CMDB CI | MISSING | mock `services/enterprise_api.py:249` | PDI client + MCP server |
| 4 Context builder (metrics, logs, runbooks, similar incidents) | PARTIAL | policy RAG only | Runbooks, Loki/Prometheus, episodic |
| 5 Ops agent observe → reason → act → validate | MISSING | ticket graph has no validate node | New incident graph |
| 6 Policy check (risk per step, scope) | PARTIAL | destructive set + gates | Engine + `PolicyRules` |
| 7 Human approval card | PARTIAL | confirm/cancel by requester | Approvals table, API, UI card |
| 8 Executor with timeout + rollback | MISSING | — | MCP executor |
| 9 Validation, rollback on failure | MISSING | — | Validation node |
| 10 Close: summary, audit, dashboard, episodic | PARTIAL | resolution + jsonl audit + `api/admin.py:165` stats | Chain audit, cost, episodic write |
| Demo limits (rate limit, sandbox only, one per visitor) | PARTIAL | `core/ratelimit.py` | Sandbox namespace, per-visitor lock |

### 2c. Vendor-risk pack — Flow 2 (design §4)

| Step | Status | Evidence | Gap |
|---|---|---|---|
| 1 Intake: vendor + PDF/DOCX upload | PARTIAL | KB upload `api/admin.py:405` (pypdf/python-docx) | `vendors`, per-vendor docs |
| 2 Ingestion with provenance (doc, page, version) | PARTIAL | chunker `rag/loader.py:37` | Page/version kept; pgvector |
| 3 Metadata extraction with citations | MISSING | not found | Extraction agent + schema |
| 4 Knowledge graph | MISSING | not found | Neo4j |
| 5 Supervisor + 3 specialists + claim verifier | MISSING | not found | — |
| 6 Reviewer accept/override/re-assess | MISSING | not found | `reviews` |
| 7 Report, PDF export, copilot | MISSING | not found | — |
| 8 Expiry monitoring | MISSING | not found | Scheduler events |
| Upload retention notice + deletion | MISSING | not found | `retain_until` + job |

### 2d. Tech stack rows (design §5)

| Row | Status | Evidence |
|---|---|---|
| Python 3.11, FastAPI, Pydantic v2 | EXISTS | `pyproject.toml` |
| LangGraph + Postgres checkpointer | PARTIAL | LangGraph yes; checkpointer optional (`agents/graph.py:47`) |
| DSPy | EXISTS | `dspy_modules/triage.py` |
| MCP servers (6) | PARTIAL | 1 read-only (`mcp_server.py`) |
| LiteLLM gateway | MISSING | not in `pyproject.toml` |
| Groq + Claude | PARTIAL | Both selectable (`core/llm.py`), not together, not via a gateway |
| Postgres 16 + pgvector | PARTIAL | Postgres 16 (`docker-compose.yml:14`); pgvector not found |
| Keyword search (BM25 now; Postgres full-text only if not worse) | PARTIAL | rank-bm25 in `rag/retriever.py`; full-text not built; eval P1-57 decides |
| Cross-encoder rerank | EXISTS | `rag/retriever.py:165` |
| Alembic | PARTIAL | 14 revisions, but base tables aren't created by Alembic (DATA_MODEL.md §1c) |
| Neo4j | MISSING | not found |
| Redis Streams + cache | MISSING | only a `redis://` option for rate limits (`core/ratelimit.py`) |
| ServiceNow PDI | MISSING | mocks only |
| Prometheus + Alertmanager | MISSING | not found |
| OpenTelemetry → Grafana/Loki/Tempo | MISSING | not found |
| LangSmith | EXISTS | `tracing/langsmith.py`, `@traceable` on all nodes |
| Prompts as versioned files | MISSING | prompts inline (`agents/knowledge_node.py:28`) |
| Evals: RAGAS + golden sets in CI gate | PARTIAL | RAGAS script; gate ineffective; no golden sets |
| React + TS + Vite + Tailwind + shadcn/ui | PARTIAL | `frontend/package.json` (no shadcn/ui) |
| Auth JWT/OTP + 4 roles | PARTIAL | JWT/OTP exist; roles `admin`/`member` (`api/models.py:94`); owner chose 5 roles |
| GCP Secret Manager + ESO | MISSING | `.env` only |
| Docker + k3s + Helm | PARTIAL | Docker (`infra/Dockerfile`); Cloud Run, no k3s/Helm |
| Terraform | MISSING | not found |
| Ansible | MISSING | not found |
| PowerShell 7 runbooks | MISSING | not found |
| CI/CD: ruff, mypy, tests, eval gate, Trivy, Helm deploy + rollback | PARTIAL | ruff + pytest (`.github/workflows/ci.yml`); no mypy (broken), Trivy or deploy |

### 2e. Governance standards (design §6)

Detail in [GOVERNANCE.md](GOVERNANCE.md).

| Standard | Status | Evidence |
|---|---|---|
| Code mgmt (protected main, PR review, conventional commits) | PARTIAL | Conventional commits in history; no CODEOWNERS; protection not verified |
| Testing (pytest, Vitest, coverage gate) | PARTIAL | pytest only |
| Security (OWASP checklist, injection filter user + retrieved, Trivy) | PARTIAL | User-text guard `core/security.py:17`; THREAT_MODEL.md now written |
| Secrets (no secrets in git, Secret Manager, gitleaks) | PARTIAL | `.env` gitignored; plaintext `smtp_pass` (P0-S1); no gitleaks |
| AI guardrails (policy engine, claim verifier, output schemas) | PARTIAL | Action gates; `NOT_COVERED` sentinel |
| Agent permissions (allow-list enforced by executor) | MISSING | not found |
| Audit logging (append-only hash chain, UI) | PARTIAL | `services/audit_log.py` |
| Change management (ServiceNow change + approval) | MISSING | not found |
| Rollback (per-action, Helm atomic, reversible Alembic) | PARTIAL | Per-revision downgrades only |
| Model/prompt governance (versioned prompts, model cards, eval gate) | MISSING | not found |
| Production deployment (staging → prod, green main, smoke) | MISSING | Manual Cloud Run; demo reported broken |
| Automation ownership (CODEOWNERS, owner + README per server/playbook) | MISSING | not found |
| Reusable libraries (shared core, packs only call core) | PARTIAL | `core/` exists; layering violated (§3b) |
| Explainability (citations, trace link in UI) | PARTIAL | `tickets.trace_url`; chunks with source in state |

### 2f. Target repository layout (design §8)

| Item | Status | Note |
|---|---|---|
| `CLAUDE.md` | EXISTS | Tracked from Phase 0-B (P0-C6) |
| `PROGRESS.md` | EXISTS | Created in Phase 0-A |
| `README.md`, `.env.example`, `.gitignore`, `docker-compose.yml`, `pyproject.toml` | EXISTS | — |
| `LICENSE` | EXISTS | MIT, added in Phase 0-B |
| `SECURITY.md`, `CODEOWNERS`, `.pre-commit-config.yaml`, `Makefile` | MISSING | P0-C7 (Makefile), P1-55 (rest) |
| `.claude/settings.json`, `commands/`, `agents/` | MISSING | P1-55 |
| `docs/` full set | EXISTS (this phase) | `docs/INCIDENTS.md` and `docs/model-cards/` are created in Phase 2 |
| `core/` | PARTIAL | — |
| `packs/ops/`, `packs/vendor/`, `worker/`, `mcp_servers/`, `prompts/`, `evals/`, `sandbox/` | MISSING | Phase 1 / 3 |
| `infra/terraform`, `infra/ansible`, `infra/helm`, `infra/pwsh` | MISSING | Phase 1 (pwsh, ansible playbooks) / Phase 2 |
| `.github/workflows/evals.yml`, `deploy.yml` | MISSING | P1-50, Phase 2 |

---

## 3. Reuse plan

### 3a. Core vs pack assignment (current file → target)

Moves happen one folder at a time with re-export shims at the old path (V2_DESIGN.md §8). Nothing is deleted until all imports have moved.

| Current | Target | Kind | Notes |
|---|---|---|---|
| `core/config.py`, `core/llm.py`, `core/dspy_config.py`, `core/ratelimit.py` | `core/` (stay) | core | `llm.py` becomes the gateway client (ADR-0004) |
| `core/security.py` | `core/security.py` | core | Also applied to retrieved text |
| `agents/state.py` `RetrievedChunk` | `core/types.py` | core | G9 |
| `agents/state.py` `TicketState` | `packs/ops/state.py` (extends `CoreState`) | ops | Category Literal derived from the registry |
| `agents/graph.py` runner parts (`build_initial_state`, checkpointer) | `core/runtime.py` | core | Topology stays in the pack |
| `agents/graph.py` topology, `_should_escalate` | `packs/ops/ticket_graph.py` | ops | — |
| `agents/intake_node.py` | `packs/ops/nodes/intake.py` | ops | Date/leave parsing helpers stay in the pack |
| `agents/knowledge_node.py` | `packs/ops/nodes/knowledge.py` | ops | Grounding prompt → `prompts/ops/` |
| `agents/action_node.py` gates (confidence, cross-user, destructive) | `core/policy.py` mechanics + `packs/ops/policy.py` rules | split | Per-intent tables → `packs/ops/registry.py` (G12) |
| `agents/action_node.py` `_post_enterprise` (retry) | `core/executor.py` | core | Generalised to MCP tools |
| `agents/escalation_node.py` | `core/escalation.py` (notify, route) + `packs/ops` groups | split | Assignee groups are pack config |
| `rag/retriever.py`, `rag/loader.py` | `core/rag/` | core | pgvector backend added (ADR-0003) |
| `rag/data/*.md` | `packs/ops/knowledge/` | ops | Sample policies |
| `dspy_modules/triage.py`, `training_data.py`, `triage_compiled.json` | `packs/ops/triage/` | ops | DSPy config stays in core |
| `tracing/langsmith.py` | `core/tracing.py` | core | + OTel |
| `services/audit_log.py` (redaction, hashing) | `core/audit.py` | core | ADR-0009 |
| `services/enterprise_api.py`, `services/iam_api.py` | `tests/doubles/` or `packs/ops/mocks/` | ops test double | ADR-0007 |
| `notifications/slack.py`, `api/email.py` senders | `core/notify/` | core | G10 |
| `storage/gcs.py` | `core/storage.py` | core | — |
| `api/models.py` ORM | `core/db/models.py` (+ pack models in packs) | core/pack | Breaks the `mcp_server.py` → `api` import |
| `api/auth.py`, `api/org.py`, `api/admin.py` (members, invites, KB) | `api/` (stay) | app | `require_role` from core |
| `api/main.py` worker loops | `worker/` | app | Redis consumer (ADR-0006) |
| `api/main.py` ticket routes, WS | `api/routes/tickets.py` | app (ops routes) | — |
| `api/a2a.py` | `api/` | app | Calls the core retriever, not a node |
| `mcp_server.py` | `mcp_servers/knowledge/` | MCP | Shim at the old path |
| `scripts/migrate_db.py` | `scripts/` (stay) | tooling | Simplified in P0-M1 |
| `frontend/` | `frontend/` (stay) | app | ADR-0002 |

### 3b. Refactors needed first (from the audit; all scheduled in Phase 0)

**Domain taxonomy duplicated**:
- `agents/state.py:33`
- `dspy_modules/triage.py:33`
- `dspy_modules/training_data.py:656`
- `agents/intake_node.py:31-49`
- `agents/action_node.py:23-80`, `:335-414`
- `agents/knowledge_node.py:28`, `:59`
- `agents/escalation_node.py:13`
- `mcp_server.py:32`

→ G11, G12.

**Layering inversions**:
- `rag/retriever.py:18` → `agents`
- `agents/escalation_node.py:6` → `api`
- `mcp_server.py:22` → `api`

→ G9, G10 (`mcp_server` handled in P1-27).

**Duplicated thresholds**: `agents/graph.py:40`, `agents/escalation_node.py:40` → G8.

**Safe order**: G8 → G9 → G10 → G11 → G12, each green on the full suite before the next starts. Only then P1-01+.

---

## 4. Number consistency check

Measured during the audit: `pytest tests/ -q` → 393 passed (66 s) on `1bcb516`; `ruff check .` clean; `mypy .`
fails before checking anything (duplicate module `test_api`). Current values live **only** in PROGRESS.md → Metrics snapshot.

### Owner decisions (2026-12-08)
- Old LLM-dependent numbers (DSPy 92.6% → 96.3%, RAGAS 1.000/0.439, latency 4.28/4.71 s, 100/100) move to "Historical (retired models)" in BENCHMARKS.md and are re-measured later with the owner's key (G6).
- Test-count badge is generated by CI; no hand-written counts anywhere (P0-C8, G7).
- `load_test.py` runs only against a throwaway local SQLite database.
- 126/128 API and 21/22 browser checks, and "12/12 live checks", are historical and not reproducible; a Playwright suite replaces them (P1-52/53).
- "CI enforces answer relevance" is removed now (P0-C4); a relevancy gate is added only after relevancy improves.

### Findings (unchanged from the audit; task that fixes each)

| ID | Finding | Fix |
|---|---|---|
| F1 | Test count: README/DEVELOPMENT say 250, BENCHMARKS 111/169, real 393 | P0-C8, G7 |
| F2 | README: "7 patterns, 13 tests"; code has 10 patterns, `test_security.py` has 21 tests | P0-C4 |
| F3 | BENCHMARKS names `llama-3.3-70b` and `llama-3.1-70b` for one run | G7 |
| F4 | README "10 concurrent users" vs BENCHMARKS 3 workers | G7 |
| F5 | `tests/load_test.py` uses the old register flow; times only the queueing | G4 |
| F6 | RAGAS CI step condition reads a step-level env var, so it's always false | G3 |
| F7 | `mypy .` not runnable; not in CI | G1, G2 |
| F8 | Old ARCHITECTURE.md DSPy figure 66.7% → 93.3% | Fixed in Phase 0-A rewrite |

### Commands to re-measure
See [EVALS.md](EVALS.md) §1 and PROGRESS.md → Metrics snapshot. Notes:
- `python -m dspy_modules.triage` **overwrites** `triage_compiled.json`; use `--eval-only` after G5.
- Live-LLM suites spend the owner's quota.

---

## 5. Tasks

Format: **ID — title**, then Goal · Files · Tests · Done when · Depends on. Every task is ≤ half a day.
Branch per task: `p0/<ID>-slug` or `p1/<ID>-slug`. Tick the box and log it in PROGRESS.md when done.

### Phase 0 — audit and foundation

**Gate:** `make dev` and `make test` work on a clean clone; every doc number comes from a command; the live demo is fixed or taken down.

- [x] **P0-A — Design docs (Phase 0-A).** Goal: PRD, ARCHITECTURE, DATA_MODEL, TECH_STACK, ADRs, USER_WORKFLOWS, API, DEV_WORKFLOW, INFRA, GOVERNANCE, THREAT_MODEL, EVALS, this roadmap, PROGRESS.md, CLAUDE.md. · Files: `docs/**`, `PROGRESS.md`, `CLAUDE.md`. · Tests: none (docs). · Done when: files exist; citations checked. · Depends: —
- [x] **P0-C6 — Track the v2 docs and CLAUDE.md.** ✅ Committed `6a5786c` (2026-12-08). Goal: the design, roadmap and agent rules are actually in git. · Files: `.gitignore` (drop `CLAUDE.md` line), `CLAUDE.md`, `PROGRESS.md`, `docs/**`. · Tests: none. · Done when: `git ls-files CLAUDE.md PROGRESS.md docs/V2_DESIGN.md docs/V2_ROADMAP.md` lists all four; `git check-ignore CLAUDE.md` prints nothing. · Depends: P0-A
- [x] **P0-D1 — Check the live demo.** Done 2026-12-08 on `feat/p0-d1-demo-check`: [DEPLOY_STATUS.md](DEPLOY_STATUS.md) (root cause: billing disabled on the GCP project). Goal: know the real state of the Cloud Run URL. · Files: PROGRESS.md, `docs/DEPLOY_STATUS.md` (added by the owner's brief). · Tests: `curl -sS -o /dev/null -w "%{http_code}"` on `/health`, `/health/deep`, `/` (read-only). · Done when: status codes and a log excerpt (owner runs `gcloud run services logs read`) recorded in PROGRESS.md. · Depends: —
- [x] **P0-D2 — Fix or take down the demo.** Done 2026-12-08: owner chose **take down** (billing stays disabled); README link removed; the owner runs the delete checklist in [DEPLOY_STATUS.md](DEPLOY_STATUS.md) §7. Goal: no broken public link. · Files: deploy config only if fixing (`infra/Dockerfile`, `.gcloudignore`, env vars); README Live Demo section. · Tests: same curls return 200 / readiness ok; or the README link removed. · Done when: either `/health/deep` returns OK publicly and one ticket resolves, or the service is deleted by the owner and README says "demo offline until Phase 2". · Depends: P0-D1. Owner runs the deploy/delete.
- [x] **P0-M2 — App startup no longer creates tables; deploy runs `alembic upgrade head`.** Done 2026-12-08 on `feat/p0-m2-migrations-only` (startup head check, compose `migrate` service, image entrypoint, advisory lock; P0-C1 and P0-C2 done in the same branch). *(Owner decision 2026-12-08, closes B18. Scheduled **after P0-D1**: the current Cloud Run deploy may rely on startup `create_all`.)* Goal: Alembic is the only way a schema is built. · Files: `api/main.py` (remove `Base.metadata.create_all` from `lifespan`, `api/main.py:231`; on startup check the DB is at Alembic head and fail with a clear message if not), deploy path (`infra/Dockerfile` entrypoint or a Cloud Run job / Helm pre-upgrade hook runs `python -m scripts.migrate_db` before the app starts), `docker-compose.yml` (migrate step before backend), `docs/DEV_WORKFLOW.md`, `docs/INFRA.md`. Tests keep their own `create_all`. · Tests: startup against an empty DB fails with the "run migrations" message; startup against a DB at head succeeds; compose brings up a migrated DB. · Done when: no `create_all` in app code (`grep -rn create_all api/ core/` is empty); deploy docs and compose run migrations first; suite green. · Depends: P0-D1, P0-M1
- [ ] **G1 — Make `mypy .` runnable.** Goal: lint command works. · Files: `pyproject.toml` `[tool.mypy]` (`explicit_package_bases = true` or exclude `tests`), maybe `tests/__init__.py`. · Tests: run `mypy .`. · Done when: mypy reports type results, not the duplicate-module error; error-count baseline recorded in PROGRESS.md. · Depends: —
- [ ] **G2 — mypy in CI (non-blocking).** · Files: `.github/workflows/ci.yml`. · Tests: CI run. · Done when: mypy step visible, `continue-on-error: true` until the baseline is 0. · Depends: G1
- [ ] **G3 — Fix the RAGAS CI condition (F6).** · Files: `.github/workflows/ci.yml` (job-level `env: GROQ_API_KEY: ${{ secrets.GROQ_API_KEY }}`, `if: env.GROQ_API_KEY != ''`). · Tests: CI with and without the secret. · Done when: the log shows the step ran when the secret is set and was skipped when it isn't. · Depends: —
- [x] **P0-C1 — Remove duplicate root Dockerfile.** Done in P0-M2 (owner). · Files: `Dockerfile` (delete). · Tests: `docker build -f infra/Dockerfile .` succeeds; `grep -rn "Dockerfile" .github docker-compose.yml DEVELOPMENT.md README.md` shows only `infra/Dockerfile`. · Done when: both checks pass. · Depends: —
- [x] **P0-C2 — Remove root `migrate_multi_tenant.py`, `migrate_otp_columns.py`.** Done in P0-M2 (owner). · Files: both (delete). · Tests: `grep -rn "migrate_multi_tenant\|migrate_otp_columns" --include=*.py --include=*.md --include=*.yml .` empty; full pytest green. · Done when: both. · Depends: —
- [ ] **P0-C3 — Untrack `memory/`.** · Files: `git rm -r --cached memory/` (already in `.gitignore`). · Tests: `git ls-files memory/` empty; files still on disk. · Done when: both. · Depends: —
- [ ] **P0-C5 — Move private prep docs out of the repo.** *(Mostly done: the owner moved both private notes files out of the repo; `.gitignore` covers both from Phase 0-B.)* Goal: the private prep notes (`NEURADESK_NOTES.md` and one other file) live outside the public repo but stay accurate. · Files: move both to a private location chosen by the owner; ignore both in `.gitignore`. · Tests: `git status` clean of both; `git ls-files` doesn't list them. · Done when: both, plus a note in PROGRESS.md where they live. · Depends: —
- [ ] **P0-C4 — README corrections.** *(Partly done in Phase 0-B: relevance-gate claim removed; MIT `LICENSE` added. Remaining: injection-guard row, hardcoded counts, historical labels.)* Goal: no false claims. · Files: `README.md`. · Change: remove "CI enforcement on … answer relevance"; injection guard row → 10 patterns with no test count; LICENSE badge → add an MIT `LICENSE` file (owner confirms) or remove the badge; remove the hardcoded "250"; label latency/RAGAS/DSPy as historical. · Tests: `grep -n "answer relevance\|250\|7 patterns" README.md` returns nothing stale. · Done when: grep clean and owner reviewed. · Depends: P0-C8 (badge URL)
- [ ] **G4 — Repair `tests/load_test.py`.** Goal: latency measurable again. · Files: `tests/load_test.py`. · Tests: new `tests/test_load_test_helpers.py` (percentiles, terminal-status detection, offline). · Done when: a 10-ticket run against a throwaway SQLite stack prints P50/P95 for all and resolved-only. · Depends: —
- [ ] **G5 — `--eval-only` for triage.** · Files: `dspy_modules/triage.py`. · Tests: stub LM; assert `triage_compiled.json` is not written. · Done when: `python -m dspy_modules.triage --eval-only` prints `x/27` and `git status` is clean. · Depends: —
- [ ] **P0-C8 — CI-generated test-count badge.** Goal: no hand-written counts. · Files: `.github/workflows/ci.yml` (parse `pytest -q` summary → badge JSON via a gist or the `shields.io` endpoint), `README.md` badge URL. · Tests: CI run. · Done when: badge shows the CI count; no test counts remain in README/DEVELOPMENT/BENCHMARKS (grep). · Depends: —
- [ ] **G6 — Re-measure on the current model (owner key).** · Files: `PROGRESS.md` metrics, `BENCHMARKS.md` (current + "Historical (retired models)"). · Runs: triage `--eval-only`, `eval_rag.py`, `eval_kb_coverage.py`, `load_test.py` (throwaway SQLite). · Done when: each metric has value + command + date + model + commit. · Depends: G3, G4, G5. Owner triggers.
- [ ] **G7 — Reconcile doc numbers.** · Files: `README.md`, `DEVELOPMENT.md`, `BENCHMARKS.md`. · Tests: optional `scripts/check_doc_numbers.py`. · Done when: F1–F4 closed; every number links to PROGRESS.md or is labelled historical. · Depends: G6, P0-C8
- [ ] **G8 — Thresholds from config only.** · Files: `agents/graph.py:40`, `agents/escalation_node.py:40`. · Tests: `tests/test_graph.py`, `tests/test_escalation_node.py`: overriding `escalation_confidence_threshold` changes routing. · Done when: `grep -n "0\.6" agents/` only in comments; suite green. · Depends: —
- [ ] **G9 — Remove rag → agents import + layering test.** · Files: new `core/types.py` (`RetrievedChunk`), `rag/retriever.py`, `agents/state.py` (re-export). · Tests: new `tests/test_layering.py` (AST: `core/`, `rag/` never import `agents`/`api`). · Done when: layering test + suite green. · Depends: G8
- [ ] **G10 — Remove agents → api import.** · Files: `notifications/email.py` (moved senders), `api/email.py` (shim), `agents/escalation_node.py`. · Tests: extend `test_layering.py`; escalation tests unchanged. · Done when: green. · Depends: G9
- [ ] **G11 — Single category registry (readers).** · Files: new `core/registry.py` (data only for now) or `packs/ops/registry.py` per ADR-0001; `dspy_modules/triage.py`, `mcp_server.py`, `agents/intake_node.py`. · Tests: `tests/test_registry.py` drift test (registry == `VALID_CATEGORIES` == `TicketState` Literal == MCP descriptions). · Done when: green, no behaviour change. · Depends: G9
- [ ] **G12 — Per-intent action tables into the registry.** · Files: `agents/action_node.py:23-80, 335-414`, `agents/escalation_node.py:13`. · Tests: parametrised over registry intents (destructive ⇒ confirm prompt + no call without confirmation). · Done when: no per-intent dicts/if-chain in `action_node.py`; existing tests unchanged and green. · Depends: G11
- [ ] **G13 — Migration tests against Postgres in CI.** Goal: the Alembic chain is proven on the production database engine on every push, not only on SQLite. · Files: `.github/workflows/ci.yml` (a `postgres:16` service container, health-checked; `TEST_POSTGRES_URL` set for the pytest step). · Tests: `tests/test_migrations.py` Postgres-parametrised cases run instead of skipping (the CI log shows them as passed, not skipped). · Done when: CI green with the 3 Postgres migration tests passing. · Depends: P0-M1
- [x] **P0-M1 — Baseline Alembic revision.** ✅ 2026-12-08: revision `0a0b0c0d0e0f` inserted *before* the old root `98496fd33522` (a guarded revision at head could not work: `98496…` fails on an empty DB first); `f6a7…` switched to batch mode; `tests/test_migrations.py` (6 tests + 3 Postgres-optional). *(Approved 2026-12-08. **Must land before any Phase 1 schema change.** The baseline comes from the current models; existing databases are stamped, not re-created.)* Goal: `alembic upgrade head` builds the full schema on an empty DB and `downgrade base` removes it. · Files: new revision creating `organizations`, `org_configs`, `users`, `tickets`, `org_knowledge_docs`, `ticket_comments` (guarded with `if not has_table`), `scripts/migrate_db.py` (empty-DB path uses `upgrade head`). · Tests: new `tests/test_migrations.py`: empty SQLite → upgrade head → schema equals `Base.metadata` → downgrade base → empty. · Done when: green. · Depends: —
- [x] **P0-S1 — Encrypt SMTP credentials at rest (HIGH PRIORITY).** Done 2026-12-08 on `feat/p0-s1-smtp-credentials` (scope widened by the owner: `slack_webhook_url` too; key renamed; see PROGRESS.md). Goal: `org_configs.smtp_pass` (`api/models.py:76`) is never stored in plaintext. · Files: `core/crypto.py` (Fernet/MultiFernet; key from `NEURADESK_ENCRYPTION_KEY`, from `.env` locally and Secret Manager in k3s), a generic `EncryptedString` SQLAlchemy `TypeDecorator` (`core/db_types.py`) on `smtp_pass`, `smtp_user` and `slack_webhook_url`, an Alembic data migration that encrypts existing non-null values (downgrade decrypts), `pyproject.toml` (declare `cryptography` explicitly; today it's only a transitive dependency of google-auth), `.env.example` (key name, no value). · Tests: `tests/test_crypto.py` (round trip, wrong key fails closed, rotation with MultiFernet); migration test on SQLite (plaintext row → ciphertext → downgrade → plaintext); startup fails with a clear error if the key is missing and encrypted rows exist. · Done when: a raw `SELECT smtp_pass FROM org_configs` returns ciphertext, the app reads plaintext through the ORM, and the suite is green. Note: today no code reads or writes the `org_configs` SMTP columns (mail uses the `SMTP_*` env vars, `api/email.py:28-31`), so the migration may find no rows. The column is still encrypted so that future per-org SMTP is safe. · Depends: P0-M1
- [x] **P0-C9 — CPU-only PyTorch image.** Done 2026-12-08 on `feat/p0-c9-cpu-torch` (sizes and compose evidence in PROGRESS.md). *(Scheduled next, before P0-C7; owner, P0-M2 review. ID C9 because C8 is the test-count badge.)* Goal: the image installs PyTorch's CPU build, not the CUDA wheels `sentence-transformers` pulls in on linux (several GB; too heavy to build on the owner's laptop), and closes B27. · Files: `infra/Dockerfile` (install `torch` from the CPU index, `https://download.pytorch.org/whl/cpu`, before the project's dependencies), `pyproject.toml` only if a pin is needed, DEVELOPMENT.md §10, INFRA.md §1. · Tests: `docker build -f infra/Dockerfile` succeeds; `docker run --rm <image> python -c "import torch; assert not torch.cuda.is_available(); print(torch.__version__)"`; `pip list` in the image shows no `nvidia-*` packages; record the image size before/after (`docker image ls`) in PROGRESS.md. · Done when: CPU-only image builds; sizes recorded; **full `docker compose up --build` from a clean volume on a separate compose project** (`-p <name>` + port override, the owner's stack untouched) works end to end, with log lines showing the `migrate` service finished (exit 0) before `backend` started, and `/health/deep` returns OK; B27 closed. · Depends: P0-M2
- [ ] **P0-C10 — Runtime image without `[dev]` extras.** *(Follow-up from P0-C9, owner.)* Goal: ragas, datasets, pytest, ruff, mypy and the other dev/eval tools are not in the runtime image; they live in CI/dev environments only. · Files: `pyproject.toml` (runtime deps vs `dev`/`eval` extras; check nothing at runtime imports a dev-only package), `infra/Dockerfile` (install `.` without extras; optional `dev` target for CI), `.github/workflows/ci.yml` if it builds the image. · Tests: image import smoke test (`python -c "import api.main"`); `pip list` in the image shows no pytest/ruff/mypy/ragas. · **Expected gain is small:** the P0-C9 dry-run puts the `[dev]` extras at 17 packages and about 16 MB (arm64) / 26 MB (amd64) of compressed downloads. The reason to do it is a smaller attack surface and a cleaner runtime, not image size. · Done when: runtime image has no dev packages, app starts, sizes recorded. · Depends: P0-C9
- [ ] **P0-C7 — Makefile.** · Files: `Makefile` (`dev`, `test`, `lint`, `migrate`, `eval-offline`). · Tests: run each target. · Done when: `make test` = pytest + ruff + mypy + `tsc --noEmit`; `make dev` starts db + mock API + backend + frontend via docker-compose. · Depends: G1
- [ ] **P0-GATE — Clean-clone check.** · Files: PROGRESS.md. · Tests: fresh clone in a temp dir, `cp .env.example .env` with test values, `make dev`, `make test`. · Done when: both succeed; gate ticked in PROGRESS.md Phase board. · Depends: all of Phase 0

### Phase 1 — core + Ops pack, local (MVP)

**Gate:** 5 chaos scenarios resolved end to end locally; eval suite above threshold.
**Scope (re-scoped in Phase 0-B, 2026-12-08):** 21 MVP tasks, 9.75 estimated days, in dependency order, aiming at about 10 working days. Every Phase 1 task is tagged `MVP` or `LATER`; LATER tasks are in "Phase 1.5 / backlog" below. Nothing was deleted.
Local Kubernetes for the sandbox uses **k3d** (k3s in Docker), matching ADR-0008. This is a proposal, confirmed in PROGRESS.md Decisions when P1-32 starts.
Phase 1 starts only after the Phase 0 gate. **P0-M1 must land before any Phase 1 schema change** (P1-14 is the first).

MVP scope notes (deviations from V2_DESIGN.md §9 Phase 1, recorded in PROGRESS.md):
- **ServiceNow:** a minimal incident server against a PDI is MVP (**P1-37a**: create, update, resolve; mocks kept for tests; credentials from env). The incident graph opens and closes a real incident for every scenario. CMDB lookup and change records (P1-30, P1-31, P1-42) are LATER.
- **Ansible and PowerShell executors** (P1-37, P1-38) are Phase 1.5, but **the Phase 2 gate requires them**. The 5 MVP scenarios are fixed with the Kubernetes tools (restart, rollback config, scale, recreate secret, clean volume).
- **pgvector** (P1-23 … P1-26, P1-57) is LATER. Runbooks are added to the current retriever (P1-27).
- **Hash-chained audit, LiteLLM, versioned prompts, the 5-role API, Vitest/shadcn/ui, Playwright and CI eval gating** are LATER. The approval check uses `admin` (which implies approver) until P1-10. The in-memory checkpointer is used until P1-09, and **the Phase 2 gate requires the Postgres checkpointer**.

| # | ID | Task | Depends on | Est. (days) |
|---|---|---|---|---|
| 1 | P1-01 | `CoreState`, `IntentSpec`, Protocols | G12, Phase 0 gate | 0.5 |
| 2 | P1-02 | Ops registry as a `PackRegistry` | P1-01 | 0.25 |
| 3 | P1-05 | Redis in compose + `core/events.py` | P1-01 | 0.5 |
| 4 | P1-34 | `POST /alerts/webhook` | P1-05 | 0.25 |
| 5 | P1-14 | `incidents`, `plans`, `plan_steps`, `approvals` tables | P0-M1 | 0.5 |
| 6 | P1-16 | Policy engine | P1-02 | 0.5 |
| 7 | P1-17 | Approval pause/resume + `/approvals` API | P1-14, P1-16 | 0.5 |
| 8 | P1-29 | Core MCP client + executor | P1-16 | 0.5 |
| 9 | P1-27 | Runbook corpus for 5 scenarios | — | 0.5 |
| 10 | P1-32 | Sandbox app + 5 chaos endpoints | — | 0.5 |
| 11 | P1-33 | Prometheus + Alertmanager + rules | P1-32 | 0.5 |
| 12 | P1-35 | `mcp_servers/kubernetes` (sandbox-scoped) | P1-29, P1-32 | 0.5 |
| 13 | P1-36 | `mcp_servers/observability` | P1-29 | 0.25 |
| 14 | P1-39 | Incident graph skeleton | P1-17, P1-29 | 0.5 |
| 15 | P1-40 | Context builder node | P1-39, P1-27, P1-36 | 0.5 |
| 16 | P1-41 | Validation + rollback node | P1-39 | 0.5 |
| 17 | P1-37a | Minimal ServiceNow MCP server: create, update, resolve incident against a PDI | P1-29, P1-39, P1-14 | 0.5 |
| 18 | P1-56 | Worker consumes `nd:events:alerts` → incident graph | P1-05, P1-34, P1-39 | 0.5 |
| 19 | P1-47 | Approval card + queue (S12) | P1-17 | 0.5 |
| 20 | P1-49 | `evals/` runner + `eval_runs` + ops golden set | P1-41, P1-56 | 0.5 |
| 21 | P1-GATE | 5 scenarios end to end locally | all MVP | 0.5 |
| | | **Total** | | **9.75** |

Risk: P1-32 (sandbox app + 5 chaos endpoints in k3d) is the task most likely to overrun its half day. If it does, split it into P1-32a (app + 2 scenarios) and P1-32b (3 scenarios), and use the time left over from tasks estimated at 0.25 d.

- [ ] **P1-01 — `CoreState`, `IntentSpec`, Protocols.** `MVP` · est 0.5 d · · Files: `core/types.py`, `core/registry.py`. · Tests: `tests/core/test_protocols.py` (a fake pack satisfies the Protocols; `typing.runtime_checkable` where useful). · Done when: mypy clean on `core/`. · Depends: G12
- [ ] **P1-02 — Ops registry as a `PackRegistry`.** `MVP` · est 0.25 d · · Files: `packs/ops/registry.py` (from G11/G12 data). · Tests: existing drift test points at it. · Done when: green. · Depends: P1-01
- [ ] **P1-05 — Redis in compose + `core/events.py`.** `MVP` · est 0.5 d · · Files: `docker-compose.yml` (redis), `core/events.py` (envelope TypedDict, `publish`, `consume`). · Tests: fakeredis unit tests. · Done when: publish/consume round-trip test green. · Depends: P1-01
- [ ] **P1-34 — `POST /alerts/webhook`.** `MVP` · est 0.25 d · · Files: `api/alerts.py`. · Tests: secret check, publish, idempotent on fingerprint (Redis `SET NX` until P1-06). · Done when: green. · Depends: P1-05
- [ ] **P1-14 — `incidents`, `plans`, `plan_steps`, `approvals` tables.** `MVP` · est 0.5 d · · Files: Alembic, `core/db/models.py` (or `packs/ops/models.py`). · Tests: migration up/down. · Done when: green. · Depends: P0-M1
- [ ] **P1-16 — Policy engine.** `MVP` · est 0.5 d · · Files: `core/policy.py`, `packs/ops/policy.py` (`PolicyRules`). · Tests: table of steps → tier, including deny outside sandbox. · Done when: green. · Depends: P1-02
- [ ] **P1-17 — Approval pause/resume + `/approvals` API.** `MVP` · est 0.5 d · · Files: `core/approval.py` (LangGraph interrupt), `api/approvals.py`. · Tests: high step pauses; approve resumes; reject escalates; decision audited. · Done when: green. · Depends: P1-14, P1-16 (in-process `MemorySaver` for the pause; the Postgres checkpointer default arrives with P1-09; role check is `admin` until P1-10)
- [ ] **P1-29 — Core MCP client + executor.** `MVP` · est 0.5 d · · Files: `core/executor.py`. · Tests: allow-list block, timeout, rollback called on failure (fake tools). · Done when: green. · Depends: P1-16
- [ ] **P1-27 — Runbook corpus for 5 scenarios.** `MVP` · est 0.5 d · · Files: `rag/data/runbook-*.md` (loaded by the current retriever; moves to `packs/ops/knowledge/` with P1-25). · Tests: retrieval test per scenario. · Done when: green. · Depends: — (P1-25 later re-indexes them into pgvector)
- [ ] **P1-32 — Sandbox app + 5 chaos endpoints.** `MVP` · est 0.5 d · · Files: `sandbox/app/`, `sandbox/k8s/`, k3d config. · Tests: each endpoint triggers its fault in a unit-level double. · Done when: `make sandbox-up` runs it in k3d. · Depends: —
- [ ] **P1-33 — Prometheus + Alertmanager + rules.** `MVP` · est 0.5 d · · Files: `sandbox/monitoring/`. · Tests: `promtool test rules`. · Done when: each scenario fires its alert locally. · Depends: P1-32
- [ ] **P1-35 — `mcp_servers/kubernetes` (sandbox-scoped).** `MVP` · est 0.5 d · · Files: `mcp_servers/kubernetes/`, RBAC yaml. · Tests: denied outside `sandbox`. · Done when: green. · Depends: P1-29, P1-32
- [ ] **P1-36 — `mcp_servers/observability`.** `MVP` · est 0.25 d · · Files: `mcp_servers/observability/` (Prometheus query, Loki logs). · Tests: httpx doubles. · Done when: green. · Depends: P1-29
- [ ] **P1-39 — Incident graph skeleton.** `MVP` · est 0.5 d · · Files: `packs/ops/incident_graph.py`. · Tests: fake tools drive observe → reason → act → validate. · Done when: green. · Depends: P1-17, P1-29
- [ ] **P1-40 — Context builder node.** `MVP` · est 0.5 d · · Files: `packs/ops/nodes/context.py`. · Tests: assembles runbook chunks, metrics, logs (doubles). · Done when: green. · Depends: P1-39, P1-27, P1-36
- [ ] **P1-41 — Validation + rollback node.** `MVP` · est 0.5 d · · Files: `packs/ops/nodes/validate.py`. · Tests: not recovered → rollback + escalate. · Done when: green. · Depends: P1-39
- [ ] **P1-37a — Minimal ServiceNow MCP server (incidents only).** `MVP` · est 0.5 d · Goal: every incident run opens and closes a real ServiceNow incident (B16 decision, ADR-0007). · Files: `mcp_servers/servicenow/` (3 tools: `create_incident`, `update_incident`, `resolve_incident` over the Table API `/api/now/table/incident`), incident graph wiring (open at start, update with the plan and validation result, resolve at close), `incidents.servicenow_sys_id`, `.env.example` (`SERVICENOW_INSTANCE_URL`, `SERVICENOW_USER`, `SERVICENOW_PASSWORD`, names only). · Tests: pytest-httpx doubles for the Table API (no network); tool contract tests; a graph test asserting create → update → resolve; with credentials unset, the run continues and records "ServiceNow unavailable". · Done when: one local chaos scenario creates and resolves a real PDI incident, with its `sys_id` stored. P1-31 later extends this server with CMDB and change records. · Depends: P1-29, P1-39, P1-14
- [ ] **P1-56 — Worker consumes `nd:events:alerts` → incident graph.** `MVP` · est 0.5 d · Goal: alerts run the Ops incident graph outside the HTTP request (design §3 step 2). · Files: `worker/main.py`, `packs/ops/incident_graph.py` (entry point). · Tests: fakeredis: an alert event creates an `incidents` row and invokes the graph; `XACK` only after the final state is saved. · Done when: `make dev` + one chaos scenario produce an incident without any API call blocking. · Depends: P1-05, P1-34, P1-39
- [ ] **P1-47 — Approval card + queue (S12).** `MVP` · est 0.5 d · · Files: `frontend/src/pages/approvals/*`. · Tests: approve/edit/reject flows. · Done when: green. · Depends: P1-17 (built inside the existing app without a router; moves under the router with P1-44/P1-46)
- [ ] **P1-49 — `evals/` runner + `eval_runs` + ops golden set.** `MVP` · est 0.5 d · · Files: `evals/`, Alembic. · Tests: runner unit tests. · Done when: 5 scenarios scored locally. · Depends: P1-41, P1-56
- [ ] **P1-GATE — 5 scenarios end to end locally.** `MVP` · est 0.5 d · · Tests: `evals/` ops golden set (P1-49); Playwright P1-53 is Phase 1.5. · Done when: 5/5 resolved, each opening and closing a real ServiceNow PDI incident (P1-37a); 0 unapproved high-risk steps; eval gates green; recorded in PROGRESS.md. · Depends: all MVP tasks

### Phase 1.5 / backlog (Phase 1 tasks tagged LATER)

Run after the Phase 1 gate, before or alongside Phase 2. Dependencies on MVP tasks still apply.

- [ ] **P1-03 — Move `agents/` → `packs/ops/` with shims.** `LATER` · · Files: `packs/ops/{state,ticket_graph}.py`, `packs/ops/nodes/*.py`; `agents/*.py` become re-exports. · Tests: full suite unchanged. · Done when: green; `agents/` contains only shims. · Depends: P1-02
- [ ] **P1-04 — Layering test covers packs.** `LATER` · · Files: `tests/test_layering.py`. · Tests: packs import only core + themselves; core never imports packs. · Done when: green. · Depends: P1-03
- [ ] **P1-06 — `processed_events` idempotency.** `LATER` · · Files: Alembic revision, `core/events.py`. · Tests: duplicate event processed once. · Done when: green. · Depends: P1-05, P0-M1
- [ ] **P1-07 — `worker/` consumes `nd:events:tickets`.** `LATER` · · Files: `worker/main.py`, `api/main.py` (publish on create; DB-poll loop behind `LEGACY_POLL_WORKER` flag). · Tests: create ticket → worker processes it (fakeredis). · Done when: existing ticket tests green both ways. · Depends: P1-06
- [ ] **P1-08 — Retries, `XAUTOCLAIM`, DLQ + admin endpoints.** `LATER` · · Files: `core/events.py`, `api/admin.py` (`/dlq`). · Tests: poison event → DLQ; transient failure → retried. · Done when: green. · Depends: P1-07
- [ ] **P1-09 — Checkpointer by default.** `LATER` *(Required by the Phase 2 gate, M2.8: approvals survive a restart.)* · · Files: `pyproject.toml` (`langgraph-checkpoint-postgres`, `psycopg[binary]`), `core/runtime.py` (`MemorySaver` on SQLite). · Tests: pause/resume across a new graph instance. · Done when: green. · Depends: P1-03
- [ ] **P1-10 — Five roles + `require_role`.** `LATER` · · Files: `api/models.py:430` pattern, `core/auth.py` (dependency), `api/admin.py`, `api/org.py`. · Tests: role matrix tests per endpoint. · Done when: `member` behaviour unchanged; new roles assignable by admin. · Depends: —
- [ ] **P1-11 — `audit_chain` + `core/audit.py` append/verify.** `LATER` · · Files: Alembic revision (table + no-update trigger on Postgres), `core/audit.py`. · Tests: append, verify, tamper detected. · Done when: green on SQLite (no trigger) and a Postgres CI service. · Depends: P0-M1
- [ ] **P1-12 — Dual-write + backfill.** `LATER` · · Files: `services/audit_log.py` → calls `core.audit`; `scripts/backfill_audit.py`. · Tests: backfill fixture file → chain verifies. · Done when: green. · Depends: P1-11
- [ ] **P1-13 — `GET /audit`, `/audit/verify`.** `LATER` · · Files: `api/audit.py`. · Tests: admin-only, org-scoped. · Done when: green. · Depends: P1-12, P1-10
- [ ] **P1-15 — `change_records` table (approvals moved to P1-14).** `LATER` · · Files: Alembic. · Tests: up/down. · Done when: green. · Depends: P1-14
- [ ] **P1-18 — Ticket confirm-action on the approval mechanism.** `LATER` · · Files: `api/main.py:596-679`, `packs/ops`. · Tests: all existing confirm/cancel tests unchanged. · Done when: green. · Depends: P1-17
- [ ] **P1-19 — LiteLLM client + routes.** `LATER` · · Files: `pyproject.toml`, `core/llm.py`, `core/config.py`. · Tests: fallback on provider error (mocked). · Done when: `get_llm()` callers unchanged; green. · Depends: —
- [ ] **P1-20 — `llm_calls` table + cost recording.** `LATER` · · Files: Alembic, `core/llm.py`. · Tests: one row per call with tokens/cost. · Done when: green. · Depends: P1-19, P0-M1
- [ ] **P1-21 — Token cap + Redis response cache.** `LATER` · · Files: `core/llm.py`. · Tests: cap exceeded → escalation path, not failure. · Done when: green. · Depends: P1-20, P1-05
- [ ] **P1-22 — `prompts/` + `prompt_versions`.** `LATER` · · Files: `prompts/ops/knowledge_answer.md` (from `agents/knowledge_node.py:28`), `core/prompts.py`, Alembic. · Tests: loader + version hash; knowledge tests unchanged. · Done when: green. · Depends: P1-03
- [ ] **P1-23 — pgvector image + `documents`/`chunks`.** `LATER` · · Files: `docker-compose.yml` (`pgvector/pgvector:pg16`), Alembic (extension, HNSW, GIN). · Tests: migration on the Postgres CI service. · Done when: green. · Depends: P0-M1
- [ ] **P1-24 — `PgVectorRetriever` backend.** `LATER` · · Files: `core/rag/pgvector.py`. · Tests: `tests/test_retriever.py` parametrised over both backends. · Done when: green. · Depends: P1-23
- [ ] **P1-25 — Backfill + shadow mode.** `LATER` · · Files: `scripts/backfill_chunks.py`, retriever shadow flag. · Tests: backfill fixture; overlap metric logged. · Done when: KB coverage eval shows no regression (owner runs). · Depends: P1-24
- [ ] **P1-26 — Flip default; KB upload writes chunks.** `LATER` · · Files: `core/config.py`, `api/admin.py:405`. · Tests: upload → searchable. · Done when: green. · Depends: P1-25; the lexical stage switches only if P1-57 passes
- [ ] **P1-28 — `mcp_servers/knowledge` (move).** `LATER` · · Files: `mcp_servers/knowledge/server.py`, `mcp_server.py` shim. · Tests: `tests/test_mcp_server.py` unchanged. · Done when: green; no `api` import. · Depends: P1-03
- [ ] **P1-30 — ServiceNow REST client.** `LATER` · · Files: `packs/ops/servicenow.py`. · Tests: pytest-httpx doubles for incident, CI, change_request. · Done when: green; no network in tests. · Depends: —
- [ ] **P1-31 — `mcp_servers/servicenow`.** `LATER` *(Extends the P1-37a server with CMDB CI lookup and change records.)* · · Files: `mcp_servers/servicenow/`. · Tests: tool contract tests. · Done when: green; README with owner. · Depends: P1-30, P1-29
- [ ] **P1-37 — `mcp_servers/ansible` + 1 playbook.** `LATER` *(Required by the Phase 2 gate, M2.7.)* · · Files: `mcp_servers/ansible/`, `infra/ansible/playbooks/remediation_disk_cleanup.yml`. · Tests: allow-list; `ansible-playbook --syntax-check`. · Done when: green. · Depends: P1-29
- [ ] **P1-38 — `mcp_servers/powershell` + 1 script.** `LATER` *(Required by the Phase 2 gate, M2.7.)* · · Files: `mcp_servers/powershell/`, `infra/pwsh/Restart-SandboxService.ps1`. · Tests: allow-list; pwsh available or test skipped with reason. · Done when: green. · Depends: P1-29
- [ ] **P1-42 — ServiceNow + change records in the graph.** `LATER` *(P1-37a already handles incidents; this adds change records for high-risk steps.)* · · Files: incident graph. · Tests: incident opened; change record for high steps. · Done when: green. · Depends: P1-31, P1-39
- [ ] **P1-43 — Episodic memory.** `LATER` · · Files: `core/memory.py`. · Tests: written only on resolved/human-closed; retrieved for a similar alert. · Done when: green. · Depends: P1-26, P1-41
- [ ] **P1-44 — Router + Vitest + shadcn/ui init.** `LATER` · · Files: `frontend/package.json`, `frontend/src/router.tsx`, `vitest.config.ts`. · Tests: one smoke Vitest per existing view. · Done when: `npm test` green; existing views unchanged. · Depends: —
- [ ] **P1-45 — Role-aware navigation (5 roles).** `LATER` · · Files: `frontend/src/App.tsx:336`. · Tests: Vitest per role. · Done when: green. · Depends: P1-44, P1-10
- [ ] **P1-46 — Incidents list + detail (S10, S11).** `LATER` · · Files: `frontend/src/pages/incidents/*`. · Tests: Vitest with mocked API. · Done when: green. · Depends: P1-44, P1-39
- [ ] **P1-48 — Audit viewer (S13).** `LATER` · · Files: `frontend/src/pages/audit/*`. · Tests: Vitest. · Done when: green. · Depends: P1-13
- [ ] **P1-50 — `evals.yml` CI workflow.** `LATER` · · Files: `.github/workflows/evals.yml`. · Tests: CI. · Done when: gates per EVALS.md §3 enforced. · Depends: P1-49, G3
- [ ] **P1-51 — Injection eval set + guard on retrieved text.** `LATER` · · Files: `core/security.py`, `evals/injection/`. · Tests: 0 actions from injected text. · Done when: green. · Depends: P1-29
- [ ] **P1-52 — Playwright e2e: ticket, confirm, admin resolve.** `LATER` · · Files: `frontend/e2e/`. · Tests: itself. · Done when: green locally and in CI. · Depends: P1-44
- [ ] **P1-53 — Playwright e2e: chaos → approval → resolved.** `LATER` · · Files: `frontend/e2e/`. · Done when: green locally. · Depends: P1-52, P1-47
- [ ] **P1-54 — Security hardening batch.** `LATER` · Hash OTPs; refuse dev OTP mode when not on localhost (SMTP encryption moved to P0-S1). · Files: `api/auth.py`, `api/models.py`, Alembic. · Tests: each case. · Done when: green. · Depends: P0-M1
- [ ] **P1-55 — Repo governance files.** `LATER` · · Files: `CODEOWNERS`, `SECURITY.md`, `.pre-commit-config.yaml` (ruff, gitleaks), `.claude/settings.json`. · Tests: `pre-commit run --all-files`. · Done when: passes. · Depends: —
- [ ] **P1-57 — Retrieval eval: BM25 vs Postgres full-text (ADR-0003).** `LATER` · Goal: decide the lexical stage on evidence. · Files: `evals/retrieval/` (runner + keyword-heavy question set), `core/rag/` (FTS lexical stage behind the interface). · Tests: runner unit tests; both stages on the same fixtures. · Done when: recall@10, top-3 hit rate and KB-coverage results for both are recorded in PROGRESS.md and ADR-0003 says which stage won. · Depends: P1-24

### Phase 2 — production (milestones)
- M2.1 Terraform modules (INFRA.md §3) planned in CI; the **owner** applies.
- M2.2 Ansible: base hardening, k3s, Helm bootstrap, monitoring stack, backups.
- M2.3 Helm charts + staging/prod values; ESO + Secret Manager.
- M2.4 `deploy.yml`: build, Trivy, Helm `--atomic` to staging on green `main`; prod on tag (owner-approved).
- M2.5 Grafana dashboards (time to resolve, tokens, cost) + LangSmith links.
- M2.6 Public sandbox with rate limits; Cloud Run retired.
- M2.7 Ansible and PowerShell executors live (Phase 1.5 tasks P1-37, P1-38): at least one remediation of each kind runs through the executor.
- M2.8 Postgres checkpointer replaces the in-memory one (Phase 1.5 task P1-09).
- **Gate:** live; one deploy rolled back on purpose; first entries in `docs/INCIDENTS.md`; model cards written; **Ansible and PowerShell executors in use** (M2.7); **Postgres checkpointer in place: a pending approval survives an API/worker restart** (M2.8); **B24 resolved: personal data masked before LangSmith tracing (or disclosed in the privacy notice)** (PROGRESS.md B24); **`ENTERPRISE_API_SECRET` is a new value from Secret Manager: the old value is compromised (published in `.env.example` and used by the retired Cloud Run demo) and must never be deployed** (PROGRESS.md B26).

### Phase 3 — Vendor-risk pack (milestones)
- M3.1 Vendor/document/chunk ingestion with provenance and retention.
- M3.2 Extraction agent + typed schema with citations.
- M3.3 Neo4j projection + concentration query (ADR-0010).
- M3.4 Supervisor + 3 specialists + claim verifier.
- M3.5 Reviewer flow, PDF export, copilot; expiry scheduler.
- **Gate:** 10 real vendor document sets assessed; reviewer override rate tracked.

### Phase 4 — run it (ongoing)
- Users and analytics; dashboards watched; every incident in `docs/INCIDENTS.md`; cost tuned (routing, cache, caps); relevancy improved, then the relevancy gate added.
