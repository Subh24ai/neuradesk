# NeuraDesk v2 — Progress

> Read this first every session (CLAUDE.md). Update it before ending every session.
> Plan and task definitions: [docs/V2_ROADMAP.md](docs/V2_ROADMAP.md). Design: [docs/V2_DESIGN.md](docs/V2_DESIGN.md).

## Status

| | |
|---|---|
| Current phase | **Phase 0 — audit and foundation** |
| Current task | **P0-C9** done on `feat/p0-c9-cpu-torch` (CPU-only PyTorch image; full compose check passed, B27 closed), PR #5 open. First CI run failed (CI installed PyPI torch 2.15.0 with CUDA; the image ships 2.12.0+cpu): fixed on the same branch with one torch pin, `constraints/torch.txt`, used by the image, CI and the local install. P0-M2 merged in `da0b63d` (PR #4). |
| Last updated | 2026-12-08 (P0-C9), branch `feat/p0-c9-cpu-torch` on `da0b63d` |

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
| 2026-12-08 | P0-C9 (CI fix) | PR #5 CI failed: `tests/test_dockerfile.py::test_torch_pin_matches_the_test_environment` (`assert '2.15.0' == '2.12.0'`): CI's `pip install -e ".[dev]"` took torch 2.15.0 from PyPI with the CUDA wheels (3,138 MB pip cache), so CI tested a different torch from the image. Owner: one source of truth. New `constraints/torch.txt` (`torch==2.12.0`, CPU index noted). `infra/Dockerfile`: `ARG TORCH_VERSION` removed; `torch-cpu` copies the file and installs `-r` it from the CPU index; `builder` uses `-c /build/constraints/torch.txt`. `.github/workflows/ci.yml`: new "Install CPU torch" step (CPU index, `-r constraints/torch.txt`) before `pip install -c constraints/torch.txt -e ".[dev]"`; pip cache key now includes `constraints/torch.txt`. Local install (DEVELOPMENT §2, DEV_WORKFLOW, README) uses the same two lines. `tests/test_dockerfile.py`: +2 tests (Dockerfile and CI read the file, no second `torch==`/`TORCH_VERSION` copy; CI step order and cache key); the venv check now compares with the file (mutation check: pin 2.15.0 → that test fails). arm64 image rebuilt: 2.12.0+cpu, 0 nvidia packages, 2.64 GB | 472 passed, 16 skipped (68.17 s); ruff clean; `mypy tests/test_dockerfile.py` clean | this commit (`fix(ci): install pinned CPU torch in CI (P0-C9)`); CI time after: recorded in the P0-C7 commit with the merge hash |
| 2026-12-08 | P0-C9 | CPU-only PyTorch image. `infra/Dockerfile`: new `torch-cpu` stage installs `torch==2.12.0` (same as the dev venv) from `https://download.pytorch.org/whl/cpu` (`TORCH_VERSION`, `TORCH_INDEX_URL` build args); `builder` builds `FROM torch-cpu` and installs `.[dev]` with `PYTHONPATH` pointing at `/install` plus the constraint `torch==2.12.0`, so pip sees the CPU torch and can never swap in the PyPI (CUDA) build. Owner: pip steps use a BuildKit cache mount (`id=pip`, `/root/.cache/pip`); `--no-cache-dir` removed; wheels stay on the build machine, never in the image (CI runners won't share it: INFRA.md §1). Runtime stage and entrypoint unchanged. New `tests/test_dockerfile.py` (8 tests). Sizes, no-nvidia check, compose run and amd64 torch layer in Metrics. B27 closed. New roadmap task **P0-C10** (runtime image without `[dev]` extras; saves only ~16 MB arm64 / 26 MB amd64 compressed, done for attack surface). Also (owner): `CLAUDE_SESSION_PROTOCOL.md` merged into CLAUDE.md "Session protocol" and deleted; `.claude/commands/*.md` committed (`settings.local.json` stays ignored); owner command `/ship` renamed `/wrap` (`ship.md` → `wrap.md`) because `/ship` is a Claude Code built-in. Docs: DEVELOPMENT §10, INFRA §1, roadmap (P0-C9 ticked, P0-C10 added) | 470 passed, 16 skipped (68.23 s); ruff clean; `mypy tests/test_dockerfile.py` clean | `feat(infra): CPU-only PyTorch image (P0-C9)` on `feat/p0-c9-cpu-torch`, pushed (PR #5) |
| 2026-12-08 | P0-M2 | Schema only from migrations. `api/main.py` startup no longer runs `create_all`; new `core/db_schema.assert_schema_at_head` refuses an empty, unversioned, behind-head or unknown-revision DB ("run: python -m scripts.migrate_db", masked URL). Compose: one-shot `migrate` service; `backend` waits for `service_completed_successfully`. Image: `infra/docker-entrypoint.sh` migrates, then `exec`s the command (`MIGRATE_ON_START=false` to skip; set for compose backend, enterprise-api, future Helm pods). `scripts/migrate_db.py`: Postgres advisory lock (`MIGRATION_LOCK_KEY`) around the whole run. Tests build DBs from migrations: `tests/_db.py` migrates a SQLite template once per session and copies it per test (conftest + 4 test files switched off `create_all`; suite time unchanged). New `tests/test_startup_schema.py` (refusals, start at head, concurrent `migrate_db` on Postgres, no `create_all` in app code, compose/entrypoint wiring). Deleted root `Dockerfile`, `migrate_multi_tenant.py`, `migrate_otp_columns.py` (P0-C1, P0-C2); only `gcloud run deploy --source .` used the root Dockerfile (retired; DEPLOY_STATUS.md annotated). `create_all` audit: none in app code, `mcp_server.py` or `services/`; kept in `scripts/migrate_db.py` (unversioned legacy DBs) and migration tests. Local proof without Docker: empty SQLite → uvicorn exit 3 with the refusal message and no tables created; `migrate_db` → app starts, `/health` and `/health/deep` 200. Full compose check aborted (CUDA torch download) → B27, P0-C9. Docs: DATA_MODEL, INFRA §1/§5, DEV_WORKFLOW, DEVELOPMENT, README, CLAUDE.md, roadmap (P0-M2, P0-C1, P0-C2 ticked; P0-C9 added) | 478 passed, 0 skipped with `TEST_POSTGRES_URL` (throwaway `postgres:16` on :5433, 69.76 s); 462 passed, 16 skipped without (67.88 s); ruff clean | `1cb3892`, merged in `da0b63d` (PR #4) |
| 2026-12-08 | P0-D2 | Owner decision (b) take down; billing stays disabled. README "Live Demo" → "Live demo: offline while v2 is built; returns in Phase 2." + Quickstart link; v1.2 table row no longer claims "live". `git grep` for the Cloud Run URL, project number and project ID: only README lines 10–12 and `docs/DEPLOY_STATUS.md` had them (nothing in frontend config, CORS lists, compose or `.env.example`); all removed. DEPLOY_STATUS.md: §0 decision, §7 take-down checklist for the owner (Cloud Run services, Artifact Registry packages, legacy GCR, `--source` upload buckets, what to do if billing blocks a delete). `ENTERPRISE_API_SECRET` marked compromised; Phase 2 gate requires a new value from Secret Manager. Roadmap: P0-D2 ticked. INFRA.md §1 updated. Rebased onto main `e2b7c24` after the P0-S1 merge (B25 closed) | 447 passed, 7 skipped (69.92 s) on `e2b7c24`; ruff clean; docs-only change | `docs(deploy): take down Cloud Run demo, record status (P0-D1, P0-D2)` on `feat/p0-d1-demo-check`, pushed |
| 2026-12-08 | P0-D1 | Read-only check of the Cloud Run demo → new `docs/DEPLOY_STATUS.md`. All paths 500/503 from Google's front end in < 0.4 s; **root cause: billing disabled on the GCP project** (`billingEnabled: False`; 38/44 WARNING+ log lines, since 2026-11-14). Deployed image is from 2026-06-02 (pre-hardening); SQLite inside the container; all secrets plain env vars; `ENTERPRISE_API_SECRET` equals the `.env.example` value; `NEURADESK_ENCRYPTION_KEY` and `SMTP_*` unset (production without SMTP blocks sign-in). Schema is created only by startup `create_all`. Options (a) fix / (b) take down written up; recommendation (b). Roadmap: P0-D1 ticked; Phase 2 gate adds "B24 resolved". INFRA.md §1 updated. No code changed; nothing deployed, updated or deleted | 447 passed, 7 skipped (70.80 s); docs-only change | same commit as P0-D2 |
| 2026-12-08 | P0-S1 | Option b (owner): secrets stay a per-org feature, encrypted at rest. New `core/crypto.py` (Fernet/MultiFernet, key `NEURADESK_ENCRYPTION_KEY`, comma-separated for rotation; errors fail closed and never contain a key or value) and `core/db_types.py` (generic `EncryptedString` TypeDecorator, `encrypted_columns`, `verify_encrypted_columns`). `org_configs.smtp_user`, `smtp_pass`, `slack_webhook_url` use it. New head `o5i6j7k8l9m0`: widen to TEXT, encrypt existing values (skips values already encrypted; stops before any change if values exist and the key is missing); downgrade decrypts and narrows. App startup refuses to start if stored secrets can't be decrypted (`api/main.py:237`). `scripts/migrate_db.py`: unversioned DBs run the data migrations in `_DATA_MIGRATIONS` before stamping head (stamping straight to head would have kept plaintext). `cryptography` declared in `pyproject.toml`; key documented in `.env.example` and INFRA.md §6. New tests: `tests/test_crypto.py`, `tests/test_secrets_not_exposed.py` (OpenAPI response schemas + WebSocket stream allow-list), 7 migration tests (4 also run on Postgres). Branch convention changed to `feat/<task-id-lowercase>-<slug>` (CLAUDE.md, DEV_WORKFLOW.md). Docs: DATA_MODEL, THREAT_MODEL, GOVERNANCE, INFRA, roadmap. **B20 fixed in the same branch (owner):** `slack_webhook_url` removed from `TicketState`, `build_initial_state` and `_load_org_context`; `notifications/slack.py` resolves the webhook from `org_configs` by `org_id` at send time and logs failures without the URL; `_post_enterprise` reads `ENTERPRISE_API_SECRET` itself (it was a traced argument) and redacts its traced output; `action_result` is redacted before entering state (new `core/redact.py`). New `tests/test_trace_secrets.py`: full graph run with a fake webhook and tracing captured via a fake LangSmith client | 454 passed, 0 skipped with `TEST_POSTGRES_URL` = throwaway `postgres:16` on :5433 (71.45 s); 447 passed, 7 skipped without (69.81 s) | `c2f600b`, merged in `e2b7c24` (PR #2) |
| 2026-12-08 | P0-M1 | Baseline Alembic revision `0a0b0c0d0e0f` creates the 6 core tables in their pre-`98496fd33522` shape and becomes the chain root (`98496…` now revises it). `f6a7b8c9d0e1` uses `batch_alter_table` (it failed on SQLite). `alembic/env.py` accepts a caller-supplied connection and keeps existing loggers. `scripts/migrate_db.py`: empty DB → `alembic upgrade head` (no more `create_all` + stamp); unversioned DB still stamped. New `tests/test_migrations.py`. `docs/DATA_MODEL.md` §1c updated. B19 fixed: new `core/db_url.py` masks DB URLs in `alembic/env.py` and the startup log; `tests/test_db_url.py`. Roadmap: G13, P0-M2 added; P0-C6 ticked. Postgres run (throwaway `postgres:16` on :5433) found `invites_code_key` drift from `c3d4e5f6a7b8`: fixed in `c3d4…` and dropped by new head `n4h5i6j7k8l9`; test now also compares unique constraints. CLI round trip on Postgres: upgrade → downgrade (only `alembic_version`) → upgrade = `n4h5i6j7k8l9` | 409 passed with `TEST_POSTGRES_URL` set (69.18 s); 406 passed, 3 skipped without (69.47 s) | `72b9a0b`, merged in `71b9eb4` (PR #1) |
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
| 2026-12-08 | P0-S1 option b: keep per-org SMTP as a feature, encrypted at rest (not drop the column). `slack_webhook_url` encrypted in the same task and migration | owner, P0-S1 plan review |
| 2026-12-08 | Encryption key env var is `NEURADESK_ENCRYPTION_KEY` (roadmap said `FIELD_ENCRYPTION_KEY`; roadmap and INFRA.md updated). Moves to Secret Manager in Phase 2; never logged | owner, P0-S1 plan review |
| 2026-12-08 | `EncryptedString` is a generic core column type (`core/db_types.py`) so per-org ServiceNow credentials reuse it; encrypted columns are write-only in the API | owner, P0-S1 plan review |
| 2026-12-08 | P0-D2: take the Cloud Run demo down (not fix); GCP billing stays disabled; next public deploy is the Phase 2 k3s sandbox (M2.6) | owner, P0-D1 review; DEPLOY_STATUS.md §0 |
| 2026-12-08 | `ENTERPRISE_API_SECRET` (current value) is compromised; Phase 2 gate: a new value from Secret Manager | owner, P0-D2; V2_ROADMAP.md Phase 2 gate |
| 2026-12-08 | P0-M2: the app never creates or alters tables; startup refuses a DB not at Alembic head; every run path migrates first (compose `migrate` service, image entrypoint, documented local command); Postgres advisory lock in `migrate_db`; tests use migrated DBs (template copy) | owner, P0-M2 plan review |
| 2026-12-08 | Root `Dockerfile`, `migrate_multi_tenant.py`, `migrate_otp_columns.py` deleted in the P0-M2 branch (P0-C1, P0-C2) | owner, P0-M2 plan review |
| 2026-12-08 | The torch pin has one source: `constraints/torch.txt`, installed from the PyTorch CPU index by `infra/Dockerfile`, CI and the local install; nothing else names a torch version | owner, PR #5 CI failure |
| 2026-12-08 | P0-C9: the image installs torch from the PyTorch CPU index, pinned to the dev venv version (2.12.0); `builder` is constrained to it so a CUDA build can never come in through `sentence-transformers` | owner, P0-C9 plan review; DEVELOPMENT.md §10 |
| 2026-12-08 | P0-C9: pip steps in `infra/Dockerfile` use a BuildKit cache mount (packages kept on the build machine, not in the image); CI caching is a later CI task | owner, P0-C9 /go |
| 2026-12-08 | `CLAUDE_SESSION_PROTOCOL.md` merged into CLAUDE.md ("Session protocol"); `.claude/commands/` is committed | owner, P0-C9 /next |
| 2026-12-08 | New P0-C9 "CPU-only PyTorch image", scheduled next (before P0-C7); the full compose check moves there | owner, P0-M2 review |
| 2026-12-08 | B20 fixed in the P0-S1 branch: no credential in LangGraph state; secrets are resolved by id at use time; traced tool calls never take a secret argument; tool results are redacted before state/trace | owner, P0-S1 review |
| 2026-12-08 | Branch convention: `feat/<task-id-lowercase>-<slug>` (was `p<phase>/<task-id>-<slug>`, never used) | owner, P0-S1 plan review; CLAUDE.md, DEV_WORKFLOW.md |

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
| B10 | ✅ Resolved in P0-S1 (`o5i6j7k8l9m0`, `EncryptedString`). Was: `org_configs.smtp_pass` stored in plaintext vs the secrets standard (design §6). The SMTP columns are still not used by code (mail uses `SMTP_*` env vars); `PUT /admin/integrations/{kind}` (API.md) will be the first writer | — | — | — |
| B11 | Design says the existing MCP server "becomes `knowledge`"; it's `mcp_server.py` at the root and imports `api.models` | Layering | P1-28 | Claude |
| B12 | ✅ Resolved in P0-D2: README no longer links to the demo; owner chose take-down. Was: demo returned 500/503 on every path because billing is disabled on the GCP project (since at least 2026-11-14). Deleting the services/images is an owner action (DEPLOY_STATUS.md §7, tracked in Ops notes) | — | — | — |
| B13 | `mypy .` fails before checking anything (duplicate module `test_api`), but CLAUDE.md lists it as the lint command | Lint not enforceable | G1 | Claude |
| B14 | V2_DESIGN.md §2 puts the shared core in `core/`, where `core/` already exists with v1 modules (`config`, `llm`, `security`) | Compatible, but core must stop depending on agents/api | G9, G10 | Claude |
| B16 | ✅ Closed as a decision (Phase 0-B): P1-37a minimal ServiceNow in the MVP; Ansible/PowerShell in Phase 1.5 and required by the Phase 2 gate; V2_DESIGN.md §9 amended. Was: Phase 1 MVP deferred ServiceNow, Ansible and PowerShell | — | — | — |
| B17 | No secret scanner installed (gitleaks, trufflehog and detect-secrets not found); the Phase 0-B secret check was a manual grep | Weaker check | Install gitleaks; add it to pre-commit and CI (P1-55) | owner |
| B18 | ✅ Done in P0-M2 (2026-12-08): startup no longer creates tables and refuses an unmigrated DB. Closed as a decision earlier: new task **P0-M2** (startup no longer creates tables; deploy runs `alembic upgrade head`), scheduled after P0-D1 because the current Cloud Run deploy may rely on `create_all`. Was: the app runs `Base.metadata.create_all` at startup (`api/main.py:231`), so there are two ways to build a schema | — | P0-M2 | — |
| B19 | ✅ Resolved in P0-M1: `alembic/env.py` printed the first 40 characters of `DATABASE_URL` (user and part of the password for Postgres). It now prints `core.db_url.mask_db_url` output (`postgresql://***@host:port/db`, query dropped); the app startup log (`api/main.py:240,242`) uses the same helper. `tests/test_db_url.py` checks the password never appears in Alembic's output | — | — | — |
| B20 | ✅ Resolved in the P0-S1 branch (owner asked to fix it there). Was: `slack_webhook_url` copied into LangGraph state, so LangSmith traces (and a future Postgres checkpointer) held it in plaintext. The same review found `ENTERPRISE_API_SECRET` passed as an argument to the `@traceable` `_post_enterprise` (traced on every enterprise call when `LANGCHAIN_TRACING_V2=true`) and the mock reset's `temp_password` in `action_result`; both fixed. See Ops notes | — | — | — |
| B24 | TicketState scan (P0-S1/B20), remaining items that are not credentials but worth watching: `org_api_url` is a base URL, but nothing stops a future admin API from storing one with `user:pass@` or a `?token=` (validate on write when `PUT /admin/integrations` lands); `raw_text` / `extracted_text` / `raw_image_b64` / `user_email` / `entities` are PII and go to LangSmith as-is | PII in traces | LangSmith input/output redaction for PII (a later task, with P1-55 or the audit work) | owner to schedule |
| B21 | ✅ Resolved (owner, P0-S1): roadmap/INFRA.md named the key `FIELD_ENCRYPTION_KEY`, the owner's brief `NEURADESK_ENCRYPTION_KEY`; the latter kept, docs updated | — | — | — |
| B22 | ✅ Resolved (owner, P0-S1): CLAUDE.md/DEV_WORKFLOW.md branch convention `p<phase>/<task-id>-<slug>` didn't match the branches actually used; now `feat/<task-id-lowercase>-<slug>` | — | — | — |
| B23 | ✅ Resolved: PROGRESS.md still said P0-M1 was "pending owner commit" after it merged in `71b9eb4` (PR #1) | — | — | — |
| B25 | ✅ Resolved 2026-12-08: P0-S1 merged in `e2b7c24` (PR #2); `feat/p0-d1-demo-check` moved onto it (fast-forward, no own commits yet). Was: P0-S1 (`c2f600b`) is pushed to `origin/feat/p0-s1-smtp-credentials` but not merged into main; the P0-D1 brief required main to include it. P0-D1 is stacked on it (same pattern as P0-M1 on `chore/v2-docs`) | P0-D1 PR depends on the P0-S1 PR | Merge P0-S1 first, then rebase `feat/p0-d1-demo-check` onto main (no conflicts expected: docs only) | owner |
| B26 | `ENTERPRISE_API_SECRET` is **compromised**: the Cloud Run services used the value published in `.env.example` (plus `ALLOWED_ORIGINS=*`, plain env vars, default compute SA) | Anyone could call the public mock enterprise API while billing was on | Take-down chosen (P0-D2). Stays open until the Phase 2 gate check: the deploy uses a new value from Secret Manager, never the published one | owner (Phase 2 gate) |
| B27 | ✅ Resolved in P0-C9: the CPU-only image builds (no nvidia packages) and `docker compose up --build` from a clean volume on project `neuradesk-p0c9` ran `migrate` (exit 0, 10:15:52.302 UTC) before `backend` started (10:15:52.506 UTC); `/health/deep` 200 (Metrics) | — | — | — |
| B28 | ✅ Resolved: owner asked for the new task as "P0-C8", which is already the CI test-count badge (roadmap, DEV_WORKFLOW §6). Used **P0-C9** instead | — | — | — |
| B15 | The two private notes files are **no longer in the repo root** at the end of Phase 0-A (present at the start of the audit; not removed by this session). They were likely moved by the owner per answer 8 | P0-C5 may already be done; the docs still need to stay accurate | Owner confirms the new location; P0-C5 then only adds `NEURADESK_NOTES.md` to `.gitignore` | owner |

## Ops notes

- **Rotate the Slack webhook if it was ever traced.** Before B20 (fixed on `feat/p0-s1-smtp-credentials`), an org's
  `slack_webhook_url` was part of LangGraph state, so every traced run (`LANGCHAIN_TRACING_V2=true`) sent it to
  LangSmith. For any org that had a webhook configured while tracing was on: regenerate the incoming webhook in Slack,
  store the new URL, and delete or restrict the old traces in the LangSmith project.
- **Rotate `ENTERPRISE_API_SECRET` if tracing was ever on.** The same review found it passed as a traced argument to
  `_post_enterprise`. Tracing is on by default in `.env.example`, so treat the secret as exposed to anyone with
  access to the LangSmith project. The mock API's `temp_password` values were traced too (mock data, no rotation needed).

- **Cloud Run demo take-down (P0-D2), owner to do:** run DEPLOY_STATUS.md §7 and record the date and results here. Status: *not yet run*. Billing stays disabled; if a delete is refused because of that, follow §7 "If a delete fails".
- **Cloud Run demo (P0-D1):** keep billing disabled. Re-enabling it instantly brings back the
  June 2026 build with a known, public `ENTERPRISE_API_SECRET` (B26). Cloud Run had `LANGCHAIN_TRACING_V2=false`, so
  the B20 rotation notes above concern local/other runs with tracing on, not this deploy. If the demo is ever
  redeployed (option a), rotate every secret it held and load them from Secret Manager (DEPLOY_STATUS.md §5a).

## Debugging stories

### `invites_code_key`: a unique constraint the models didn't have (P0-M1, 2026-12-08)

- **Symptom.** The P0-M1 migration tests passed on SQLite but failed on a throwaway Postgres 16 (port 5433):
  after `alembic upgrade head`, the `invites` table did not match `Base.metadata`. It had an extra unique
  constraint `invites_code_key` next to the model's unique index `ix_invites_code`. (The exact failing assertion
  text was not recorded in the log; this summary comes from the P0-M1 Decisions row and the `n4h5i6j7k8l9` docstring.)
- **How it was found.** Running `tests/test_migrations.py` with `TEST_POSTGRES_URL` set. This was the first time the
  chain had been checked against the models on Postgres. The check was then extended to compare unique
  constraints too (`_assert_schema_matches_models`).
- **Root cause.** Revision `c3d4e5f6a7b8` declared `sa.Column('code', ..., unique=True)` *and* created
  `ix_invites_code` with `unique=True`, while the model only defines the unique index. Postgres turns column-level
  `unique=True` into a named constraint (`<table>_<column>_key`), so the column ended up with two uniqueness
  guarantees. SQLite creates an unnamed constraint that the inspector doesn't report by name, so SQLite runs looked clean.
- **Fix.** `c3d4e5f6a7b8` no longer passes `unique=True` on the column, so fresh databases are correct. New revision
  `n4h5i6j7k8l9` runs `ALTER TABLE invites DROP CONSTRAINT IF EXISTS invites_code_key` on Postgres for databases
  that already ran the old version. Its downgrade is a no-op, because the index still enforces uniqueness. Committed in `72b9a0b`.
- **Prevention.** (1) The schema-equality test compares tables, columns, indexes, **unique constraints** and types.
  (2) Run it on Postgres, not only SQLite: in CI via G13 (Postgres service container), locally via `TEST_POSTGRES_URL`.
  (3) Rule for new revisions: declare uniqueness exactly as the model does, either an index or a constraint, never both.

## Metrics snapshot

Only values produced by a command are listed. Everything else is "not re-measured" until G6.

| Metric | Value | Command | Date | Model | Commit |
|---|---|---|---|---|---|
| Backend tests | 472 passed, 16 skipped (Postgres-only tests), 0 failed | `pytest tests/ -q -p no:warnings` | 2026-12-08 | n/a (offline) | `da0b63d` + P0-C9 working tree |
| Test suite runtime | 68.17 s | `pytest tests/ -q -p no:warnings` | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| CI run time, before P0-C9 fix (PyPI torch + CUDA) | job 4 m 10 s: setup-python 39 s (restores a **3,138 MB** pip cache, CUDA wheels), install 94 s, pytest 86 s, cache save 27 s | `gh run view 48033143024 --json jobs` (last green `main` run) | 2026-12-08 | n/a | `da0b63d` |
| CI run time, after P0-C9 fix (CPU torch) | not yet measured: first run on the PR; recorded with the merge hash in the P0-C7 commit | `gh run view <run> --json jobs` | — | — | — |
| Image size before P0-C9 (**estimate**, not built) | ~3,258 MB arm64 / ~3,116 MB amd64 of compressed wheel downloads, 184 packages (18 CUDA-only packages = 2,575 / 2,338 MB) | `pip install --dry-run --report` of `.[dev]` in `python:3.11-slim` per platform, sizes from HTTP HEAD of each wheel URL | 2026-12-08 | n/a | `da0b63d` |
| Wheel downloads after P0-C9 (**estimate**) | ~365 MB arm64 / ~447 MB amd64, 166 packages (runtime-only ~349 / ~421 MB; `[dev]` extras ~16 / ~26 MB) | same dry-run with torch from the CPU index | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| Image size after P0-C9 (arm64, real) | **2.64 GB** (`neuradesk:p0c9`, uncompressed) | `docker build -f infra/Dockerfile -t neuradesk:p0c9 .` then `docker image ls neuradesk:p0c9` | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| CUDA in image (arm64) | 0 nvidia packages; `torch 2.12.0+cpu`, `torch.cuda.is_available()` False; build log: 0 `nvidia` lines | `docker run --rm --entrypoint sh neuradesk:p0c9 -c 'pip list \| grep -ci nvidia; python -c "import torch; …"'` | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| amd64 torch layer | builds; resolves `torch-2.12.0+cpu-cp311-cp311-manylinux_2_28_x86_64.whl` (192.2 MB); 0 `nvidia` lines | `docker buildx build --platform linux/amd64 --target torch-cpu -f infra/Dockerfile .` | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| Compose from a clean volume | new volume `neuradesk-p0c9_postgres-data`; `migrate` ran baseline → `o5i6j7k8l9m0`, exit 0, finished 10:15:52.302 UTC; `backend` started 10:15:52.506 UTC; `/health/deep` 200 `{"db":"ok","rag":"ok","llm":"ok"}` (llm = key present, no API call); then `down -v` | `docker compose -p neuradesk-p0c9 -f docker-compose.yml -f <override: ports 15432/18000/18001> up --build -d`; `docker inspect` State times; `curl localhost:18000/health/deep` | 2026-12-08 | n/a | `da0b63d` + P0-C9 working tree |
| Migration chain on empty SQLite | 0.42 s (real) | `time alembic upgrade head` (scratch `DATABASE_URL`) | 2026-12-08 | n/a | `6e0963f` |
| Live demo endpoints | `/` 500 (0.381 s); `/health`, `/health/deep`, `/docs`, `/.well-known/agent.json` 503 (0.308–0.360 s); Google front-end pages | `curl -sS -m 60 -w "%{http_code} %{time_total}"` per path | 2026-12-08 08:46 UTC | n/a | live revision `neuradesk-00009-4q7` |
| Backend tests incl. Postgres | 478 passed, 0 skipped, 0 failed (69.76 s) | `TEST_POSTGRES_URL=… pytest tests/ -q -p no:warnings` (throwaway `postgres:16` on :5433) | 2026-12-08 | n/a (offline) | `6e0963f` + P0-M2 working tree |
| Startup refusal on empty DB | uvicorn exit 3, `SchemaNotAtHeadError: … has no schema … run: python -m scripts.migrate_db`; 0 tables created. After `migrate_db`: `/health` 200, `/health/deep` 200 (db/rag/llm ok) | `uvicorn api.main:app --port 18000` on a scratch SQLite `DATABASE_URL`, before/after `python -m scripts.migrate_db` | 2026-12-08 | n/a | `6e0963f` + P0-M2 working tree |
| Alembic round trip (empty SQLite) | upgrade head → downgrade base (only `alembic_version` left) → upgrade head = `o5i6j7k8l9m0` | `alembic upgrade head && alembic downgrade base && alembic upgrade head` (scratch `DATABASE_URL`) | 2026-12-08 | n/a | `71b9eb4` + P0-S1 working tree |
| Alembic round trip (empty Postgres 16) | upgrade head → downgrade base (only `alembic_version` left) → upgrade head = `o5i6j7k8l9m0`, twice | same, `DATABASE_URL` = throwaway container on :5433 | 2026-12-08 | n/a | `71b9eb4` + P0-S1 working tree |
| Tests collected | 393 | `pytest tests/ --collect-only -q` | 2026-12-08 | n/a | `1bcb516` |
| Ruff | 0 findings | `ruff check .` | 2026-12-08 | n/a | `71b9eb4` + P0-S1 working tree |
| mypy (new P0-S1 modules only) | 0 issues in 3 files | `mypy core/crypto.py core/db_types.py core/redact.py` | 2026-12-08 | n/a | `71b9eb4` + P0-S1 working tree |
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

(After `feat/p0-c9-cpu-torch` is reviewed and merged.)

1. **P0-C7** — Makefile (`dev`, `test`, `lint`, `migrate`, `eval-offline`). Depends on G1 for the `mypy` part of `make test`; can start with the other targets.
2. **G1** — Make `mypy .` runnable (duplicate module `test_api`), so the lint command in CLAUDE.md and `make test` work.
3. **G13** — Postgres service container in CI, so the 16 Postgres-only tests run on every PR.

Then: G3 → P0-C8 (CI test-count badge) → P0-C10 (runtime image without `[dev]` extras) on the way to the Phase 0 gate.
