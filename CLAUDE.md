# NeuraDesk: governed agentic IT service platform

## What this is
A multi-tenant platform that resolves IT service requests and infrastructure
incidents. v1 is a fixed four-node LangGraph pipeline with mock enterprise APIs
(hardened in Phase 0). v2 replaces it with a supervisor and domain agents that
plan and call real tools, inside limits enforced by code: policy engine,
approvals, executor and hash-chained audit.

## Source of truth for v2
Read these before any v2 work. If code and these docs disagree, stop and ask.
- docs/v2/FEATURES.md: features (IDs such as A5, S1, T4), principles, decisions
- docs/v2/RECONCILE.md: conflicts with the earlier design, open questions
- docs/v2/ARCHITECTURE.md, DATA_MODEL.md, API.md: the design
- docs/v2/ROADMAP.md: plan of record is option D as amended by Decision 12,
  milestones B1–B14 (§0; B7 and B10 moved out to §0.5), with
  their order, tests and exit checks. M1–M26 (§2–§3) are the v2.1 reference
- docs/audit/ and the pre-v2 status audit are private and gitignored: never
  `git add` them. Nothing in v2 depends on them

## Session rule: one milestone per session
- v2.0 is option D as amended by Decision 12: 57 features, hard cap 40 working
  days. Features tagged v2.1, Later, Incident track or Deployment phase in
  FEATURES.md are out of scope; don't build them early.
- Each session works on exactly one ROADMAP milestone, named at session start.
  Never start the next milestone, even if this one finishes early.
- Check the milestone's entry conditions first (dependencies merged, questions
  answered). If one fails, stop and say which.
- `main` is frozen v1. Never touch it: no commits on it, no merges into it, no
  pushes to it. The v2 base branch is `mainV2`.
- Pushing (exception, set by Subhash): Claude Code may push milestone branches
  (`v2/*`) and open their pull requests into `mainV2`. It never merges, never
  pushes to `main` or `mainV2`, and never deploys. Before every push, run
  `git log --format='%ae %ce' origin/mainV2..HEAD` and stop if any address
  isn't Subhash's GitHub noreply address.
- One branch and one pull request per milestone: cut `v2/Bnn-short-name` from
  `mainV2` and merge it back into `mainV2` via the pull request.
  One commit per finished task; message `feat(Bnn): <what> [feature IDs]`.
  Update the Status column in ROADMAP.md.
- The pull request lists every new package with the reason for it. Ask before
  installing any of them (approval is per milestone).
- Ask for a plan before writing code, then follow the approved plan.
- Cite feature IDs in plans, commits, tests and docs.

## v2 principles (from FEATURES.md, enforced in code)
1. The executor enforces safety, never the prompt. A model proposes; only
   executor/ calls tools, and only with a policy decision (and an approval when
   required) for the exact plan hash.
2. Fail closed. Unknown tool, target, category, policy input, error class or
   LLM output → deny, ask one clarifying question, or hand off to a human.
   Never guess, never retry blindly; an unknown outcome is never retried.
3. Identity comes from the JWT, API key or a verified integration, never from
   ticket text. Names in text are resolved against the org directory and
   external_identities only.
4. Every action is reversible (tool spec declares a rollback) or explicitly
   approved as irreversible, and every action and state change is audited.
5. Build once, reuse: one agent loop, one executor, one policy engine, one tool
   registry. Domain behaviour is configuration (AgentSpec, tool specs, org
   policy), not new code paths. No domain words in core/.
6. Every published number comes from a reproducible eval or load test in the
   repo. BENCHMARKS.md and README numbers are written only from those runs.

## Definition of done (every task and milestone)
- Tests: written alongside the code; full suite green on Postgres; every agent
  node and every tool has a test; the milestone's listed tests exist and pass.
- Eval gate: if prompts/, llm/, agents/, knowledge/ or dspy_modules/ changed,
  `make eval` ran and no suite fell below evals/thresholds.yaml. Results are
  stored with commit, model and prompt versions.
- Docs: docs/v2/* updated where behaviour, tables, endpoints or events changed;
  new env vars in .env.example (names only); ROADMAP status updated.
- Audit entry: every new code path that changes state, makes a policy
  decision, requests or decides an approval, is denied or refused, or reads
  sensitive data writes an S10 audit event (same transaction; reads before the
  data is returned), with a test proving it. List: DATA_MODEL.md §4.1a.
- Checks: `make check` green (ruff, mypy per package with no new errors,
  pytest, frontend tsc and build, layering test). Migrations reversible
  (except the planned contract migration).

## Non-negotiable code rules
- Every function has type hints and a docstring.
- No secrets in code, logs, traces, prompts, run state, audit rows or Postgres.
  Locally use .env (gitignored, never read or printed by Claude Code); in
  cloud use Secret Manager references.
- Every external call has a timeout, structured error logging, and an error
  class (transient / permanent / unknown).
- Every tool call carries an idempotency key (T14).
- Destructive or risky actions follow the policy engine: requester confirms
  only their own low-risk actions; risky ones need an approver who is not the
  requester or plan author. Never auto-execute them.
- Fail closed on audit: code that acts or changes state doesn't proceed if its
  audit event can't be written. Write the event in the same transaction as the
  change; before an external call, commit the `started` event first. A refusal
  stays a refusal when its event fails. Each new path has a test that breaks
  `audit.append` and shows that nothing happened.
- Tracing on every agent node and tool call (LangSmith redacted + OpenTelemetry);
  no silent execution.
- Agent state is a TypedDict; no raw dicts in LangGraph nodes; no secrets in state.
- Knowledge lookups go through one retriever interface: in v2.0 that is
  rag/retriever.py (HybridRetriever); from v2.1 it is knowledge/ (pgvector +
  Postgres full-text + rerank). Never query FAISS, BM25 or SQL directly.
- LLM calls go through llm/ routes; never import a provider SDK or hard-code a
  model id elsewhere. Prompts are versioned files in prompts/.
- Mock connectors only in tests and the offline demo, labelled is_mock.
- Latency targets come from the L11 load test, not from this file.

## Stack
- Python 3.11, FastAPI, LangGraph (Postgres checkpointer), DSPy (triage)
- LLM gateway: LiteLLM as a library; providers and budgets are config
  (FEATURES.md Decision 6; never a default in code)
- PostgreSQL 16 everywhere, tests included (Cloud SQL in production; pgvector
  from v2.1), Redis Streams on the k3s VM (single point of failure), Alembic
- MCP tool servers (Streamable HTTP): servicenow, okta, notify, knowledge,
  kubernetes, ansible, powershell, observability; mocks for tests
- React + TypeScript + Vite frontend
- OpenTelemetry (vendor-neutral OTLP) to a local grafana/otel-lgtm container until
  deployment, then Grafana Cloud free tier (Decision 12); LangSmith
  (redacted); Prometheus/Alertmanager for the sandbox; Terraform, Ansible, Helm
- Cloud Run for api, worker and MCP servers; k3s VM for the sandbox and runners

## Project structure (target; see ARCHITECTURE.md §4 for the import rule)
neuradesk/
  api/  worker/  runtime/  agents/  policy/  executor/  tools/  llm/
  knowledge/  audit/  events/  connectors/  core/  mcp_servers/  prompts/
  evals/  sandbox/  infra/  frontend/  alembic/  tests/  scripts/  docs/
Until a milestone moves a module, its v1 location (rag/, services/,
tracing/, notifications/, dspy_modules/) stays valid.

## Key commands
- Local stack: make dev (docker-compose: Postgres, Redis, api, mocks, frontend; worker from B2)
- Tests: make test   (pytest tests/ -v against Postgres)
- All checks: make check
- Evals (from B3): make eval (spends LLM quota: ask first) / make eval-offline
- Migrations: make migrate (scripts.migrate_db, which runs alembic upgrade head)

## Never do (Claude Code)
- Push anything except a `v2/*` branch (see the exception above), deploy, run
  terraform apply, or kubectl/helm against staging or production. Never merge.
- Read, print or edit .env; print secret values.
- Add a dependency without asking (ROADMAP lists which milestone needs which).
- Change README or BENCHMARKS numbers by hand.
- Rewrite git history; commit docs/audit/.
- Run paid evals or real-connector tests without asking.
