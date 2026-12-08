# NeuraDesk — Development Workflow (v2)

> 2026-12-08, Phase 0-A. [../DEVELOPMENT.md](../DEVELOPMENT.md) covers v1 internals in depth; this file
> covers *how work gets done* in v2. **(planned)** = not available yet.

## 1. Local setup from a clean clone (works today)

Prerequisites: Python 3.11, Node 20+, a Groq API key (only for live LLM runs; tests need none), Docker optional.

```bash
git clone https://github.com/Subh24ai/neuradesk.git && cd neuradesk
python3.11 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install --index-url https://download.pytorch.org/whl/cpu -r constraints/torch.txt   # CPU torch, pinned
pip install -c constraints/torch.txt -e ".[dev]"
(cd frontend && npm install)
cp .env.example .env            # then fill GROQ_API_KEY, ENTERPRISE_API_SECRET, API_SECRET_KEY
# Database: either SQLite (add DATABASE_URL=sqlite:///./neuradesk_local.db to .env)
# or Postgres: docker-compose up -d db
python -m scripts.migrate_db    # required: the app never creates tables (P0-M2)
pytest tests/ -q                # hermetic: throwaway SQLite, offline LLM
```

**Schema = migrations only (P0-M2).** The app refuses to start unless the database is at Alembic
head, and the message says `run: python -m scripts.migrate_db`. Every way of running it migrates
first: the command above (SQLite or Postgres); `docker compose up --build`, where a one-shot
`migrate` service completes before `backend` starts; and the image entrypoint
(`infra/docker-entrypoint.sh`, skipped with `MIGRATE_ON_START=false`). Tests build their databases
from the migrations too: `tests/_db.py` migrates a SQLite template once per run and copies it per test.

Run (three terminals): `uvicorn services.enterprise_api:app --port 8001`,
`uvicorn api.main:app --reload --port 8000`, `cd frontend && npm run dev` → http://localhost:3000.

**Planned (Phase 0 task P0-C7, the Phase 0 gate):** `make dev` (compose: Postgres, mock API, backend,
frontend; later Redis, Neo4j, Prometheus, sandbox) and `make test` (pytest + ruff + mypy + frontend
type check). The gate is that both work on a clean clone.

## 2. Branches, commits, PRs

- One roadmap task per branch: `feat/<task-id-lowercase>-<slug>`, e.g. `feat/p0-s1-smtp-credentials`, `feat/g1-mypy-runnable`, `feat/p1-17-approval-pause-resume`.
- Conventional commits: `feat:`, `fix:`, `chore:`, `docs:`, `test:`, `refactor:`, with the task id in the body.
- `main` is protected (planned, GOVERNANCE.md): PR + green CI + review. Claude Code can review; the owner merges.
- No Claude co-author trailer in commits (owner preference).

## 3. The daily Claude Code loop

```mermaid
flowchart TD
  A[Read PROGRESS.md: Status + Next 3 tasks] --> B[Read the task in docs/V2_ROADMAP.md<br/>goal, files, tests, done-when, depends-on]
  B --> C{Dependencies done?}
  C -- no --> A
  C -- yes --> D[git switch -c feat/task-id-slug]
  D --> E[Plan mode: plan, owner reviews]
  E --> F[Write failing tests first]
  F --> G[Implement smallest change]
  G --> H[pytest + ruff + mypy + tsc locally]
  H --> I{Green and done-when met?}
  I -- no --> G
  I -- yes --> J[Owner reviews the diff]
  J --> K[Update PROGRESS.md task log + metrics<br/>tick the box in V2_ROADMAP.md]
  K --> L[Commit, push, PR]
```

Rules for Claude Code (also in CLAUDE.md): one task per session; never run `terraform apply`,
deploys, or `python -m dspy_modules.triage` (recompiles) without asking; never read `.env`.

## 4. Testing pyramid

```mermaid
flowchart TB
  E2E["E2E: Playwright browser flows (planned P1)<br/>few, slow, run on PR to main + nightly"]
  EVAL["Evals: triage, RAGAS, KB coverage, ops golden, vendor golden<br/>live LLM, gated by secret (docs/EVALS.md)"]
  INT["Integration: FastAPI TestClient, graph runs with fake LLM,<br/>pytest-httpx mocks, SQLite/Postgres (existing)"]
  UNIT["Unit: pure functions, nodes, policy rules, registry drift,<br/>layering AST test (existing + planned); Vitest for frontend (planned)"]
  E2E --- EVAL --- INT --- UNIT
```

- Unit and integration tests must stay hermetic: no network and no real keys, as `tests/conftest.py` enforces today.
- Every agent node has a test (CLAUDE.md). Every new Protocol implementation gets a contract test.
- Tests are written alongside the code, not after.

## 5. Definition of done (every task)

- [ ] Done-when criteria in V2_ROADMAP.md met and shown (command output in the PR).
- [ ] New/changed behaviour has tests; `pytest tests/ -q` green; count recorded in PROGRESS.md.
- [ ] `ruff check .` clean; `mypy .` not worse than baseline (after G1); `npx tsc --noEmit` clean if the frontend changed.
- [ ] Type hints + docstrings on every new function; agent state stays `TypedDict`.
- [ ] Layering test green; no new import from core → packs/api.
- [ ] No secrets, no hand-written metrics in docs; any number has a command + date + model + commit.
- [ ] Docs touched if behaviour or API changed (API.md, DATA_MODEL.md, ARCHITECTURE.md).
- [ ] Alembic migration has a working `downgrade()` if schema changed.
- [ ] PROGRESS.md updated (task log, next 3 tasks).

## 6. CI stages

| Stage | Today (`.github/workflows/ci.yml`) | v2 (planned) |
|---|---|---|
| Install | `pip install -e ".[dev]"` | + `npm ci` (frontend) |
| Lint | `ruff check .` | + `mypy .` (G2), `tsc --noEmit`, gitleaks |
| Unit/integration | `pytest tests/ -v --tb=short --ignore=tests/eval_rag.py` | + coverage gate, Vitest, layering test |
| Badge | — | test count published from pytest (P0-C8) |
| Evals | RAGAS step, likely never runs (V2_ROADMAP F6) | `evals.yml`: triage, RAGAS faithfulness, KB coverage, ops golden; runs on prompt/model changes + nightly |
| Build | — | Docker image, Trivy scan |
| Deploy | manual | `deploy.yml`: Helm `--atomic` to staging on `main`; prod on tag, owner-approved environment |
| Smoke | — | `/health/deep` + one golden ticket + one chaos scenario on staging |

## 7. Environments

| Env | Where | Data | LLM | Who deploys |
|---|---|---|---|---|
| local | laptop, docker-compose | SQLite or local Postgres; mocks | offline in tests; Groq for manual runs | developer |
| CI | GitHub Actions | throwaway SQLite (Postgres service planned for pgvector tests) | none, except the eval job with a secret | automation |
| staging | k3s namespace `neuradesk-staging` (Phase 2) | seeded demo org, ServiceNow PDI | Groq + Claude via LiteLLM, low caps | CI on green `main` |
| prod | k3s namespace `neuradesk-prod` (Phase 2) | real demo users, retention enforced | same, daily caps | owner approves (GitHub environment) |
| today | Cloud Run (reported broken, P0-D1/D2) | — | Groq | owner, manual |

## 8. Release and rollback

- Release = git tag `vX.Y.Z` on `main` → image `:X.Y.Z` → `helm upgrade --atomic` to prod (planned).
- App rollback: `helm rollback neuradesk <rev>`. `--atomic` rolls back on failed readiness automatically. Phase 2 gate: one rollback done on purpose and written up in `docs/INCIDENTS.md`.
- DB rollback: every migration has a tested `downgrade()`. Destructive schema changes are split into expand → migrate → contract across releases.
- Agent-action rollback: per plan step (`rollback_tool`), not by redeploying.
- Prompt rollback: revert the prompt file version; the eval gate re-runs.

## 9. How numbers are measured and recorded

1. Run the command listed for the metric in PROGRESS.md → Metrics snapshot (commands come from V2_ROADMAP.md §4c and EVALS.md).
2. Record value, command, date, model and commit in PROGRESS.md, and nothing else. README, BENCHMARKS.md and the other docs link to PROGRESS.md or are generated from it (planned).
3. Values from retired models move under "Historical (retired models)" in BENCHMARKS.md and are never presented as current.
4. Live-LLM measurements use the owner's key and run only when the owner asks.
5. `tests/load_test.py` runs only against a throwaway local SQLite database.
