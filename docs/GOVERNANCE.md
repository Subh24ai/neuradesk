# NeuraDesk v2 — Governance

> 2026-12-08, Phase 0-A. Maps every standard in [V2_DESIGN.md §6](V2_DESIGN.md) to its mechanism,
> what exists today (with citations), and the task that closes the gap. **(planned)** = not built.

## 1. Standards → mechanisms

| Standard | Mechanism (target) | Today | Gap closed by |
|---|---|---|---|
| Code management, version control | Monorepo, protected `main`, PR review, conventional commits, `CODEOWNERS` | Monorepo on GitHub; conventional commits in history (`git log`); no branch protection or `CODEOWNERS` file found | P0: enable protection (owner, GitHub settings); P1: `CODEOWNERS` |
| Testing | pytest + Vitest, coverage gate | pytest suite, hermetic (`tests/conftest.py:15`, `:27`); no coverage gate; no frontend tests | P1 Vitest, coverage gate in CI |
| Security | OWASP LLM Top 10 checklist, injection filter on user **and retrieved** text, I/O validation, Trivy | Injection guard on user text (`core/security.py:17`, applied `agents/intake_node.py:493`); Pydantic input limits (`api/models.py:450`); security headers (`api/main.py:297`) | [THREAT_MODEL.md](THREAT_MODEL.md); P1 guard on retrieved text; Trivy in CI |
| Credentials / secrets | No secrets in git; Secret Manager → k8s Secret (ESO); gitleaks pre-commit | `.env` gitignored; `.env.example` documents keys; `org_configs` secrets (`smtp_user`, `smtp_pass`, `slack_webhook_url`) encrypted at rest with Fernet, key `NEURADESK_ENCRYPTION_KEY` from env (P0-S1, `core/db_types.py`); app refuses to start if stored secrets can't be decrypted; encrypted columns never in an API response (`tests/test_secrets_not_exposed.py`) | INFRA.md §6; P1 secret refs for per-org integrations; gitleaks |
| AI guardrails | Policy engine (risk scoring, deny-lists), claim verifier, output schemas | Destructive set + confirmation (`agents/action_node.py:23`, `:532`); pre-action confidence gate (`:474`); cross-user gate (`:490`); leave-length gate (`:268`); KB `NOT_COVERED` sentinel (`agents/knowledge_node.py:43`) | P1 policy engine + `PolicyRules`; P3 claim verifier |
| Agent permissions | Per-agent tool allow-list + scope, enforced by the executor and by k8s RBAC, never by the prompt | Action identity always from JWT (`agents/action_node.py:335` docstring); no tool allow-list | P1 executor allow-list; INFRA.md §5 sandbox-only RoleBinding |
| Audit logging | Append-only hash-chained `audit_chain`, viewable in UI, PII redaction kept | JSON-lines file with PII redaction and hashed token (`services/audit_log.py:28`, `:46`) | ADR-0009; DATA_MODEL.md §5b |
| Change management | High-risk action = ServiceNow change record + approval before execution | Requester confirms own destructive action (`api/main.py:596`) | ADR-0007; P1 approvals + change records |
| Rollback | Per-action rollback step; Helm `--atomic`; reversible Alembic | Alembic downgrades exist per revision, but the base schema is not in Alembic (DATA_MODEL.md §1c) | P0-M1 baseline migration; P1 `rollback_tool` per step; P2 Helm |
| Model / prompt governance | Prompts as versioned files, model card per pack, eval gate on change | Prompts inline in code (e.g. `agents/knowledge_node.py:28`); compiled DSPy JSON committed (`dspy_modules/triage_compiled.json`) | P1 `prompts/` + `prompt_versions`; model cards in `docs/model-cards/` |
| Production deployment | staging → prod namespaces, deploy only from green `main`, smoke tests | Manual Cloud Run deploy; demo reported broken | P0-D1/D2; P2 `deploy.yml` |
| Automation ownership | `CODEOWNERS`; each MCP server and playbook has an owner + README | One MCP server (`mcp_server.py`), documented in README | P1 per-server README; `CODEOWNERS` |
| Reusable code libraries | Shared core package; packs call core only | `core/` exists but layering is violated (V2_ROADMAP §3b) | G9–G12, ADR-0001, layering AST test |
| Explainability | Citations on every finding; UI link to LangSmith trace | Trace URL stored per ticket (`tickets.trace_url`, `api/models.py:113`); retrieved chunks with source in state (`agents/state.py:11`) | P1 incident view links; P3 citations required by verifier |

## 2. Risk tiers for agent actions (policy engine, planned)

| Tier | Examples | Execution rule | Records |
|---|---|---|---|
| `auto` | Read metrics, read logs, search KB, read CMDB | Runs without approval | audit |
| `low` | Restart a pod in `sandbox`, re-run a health check | Runs; operator notified; rollback defined | audit |
| `high` | Config change, scale-down, delete, cert rotation, any IAM change, today's `access_revoke`/`account_lock`/`account_delete` | Pauses; `approver` decides; ServiceNow change record | audit + approval + change record |
| `deny` | Anything outside the agent's namespace/tool allow-list; any production namespace | Never runs; escalates | audit (denied) |

Rule: the risk tier comes from pack `PolicyRules` + core scope checks, **never** from the LLM's own
claim about risk.

## 3. Model and prompt governance (planned)

- Prompt files: `prompts/<pack>/<prompt_id>.md` with front-matter `version` (semver), `owner`, `eval_suites`.
- A prompt or model change triggers the eval suites listed in its front-matter ([EVALS.md](EVALS.md)); merge is blocked if a gated metric falls below threshold.
- `prompt_versions` records hash + commit; every `llm_calls` row references the version used.
- Model card per pack in `docs/model-cards/<pack>.md`: intended use, models and routes, eval results (linked from PROGRESS.md), known limits, human-oversight points.
- DSPy recompilation (`python -m dspy_modules.triage`) overwrites the compiled program; only the owner triggers it, and the result is a reviewed PR with eval output.

## 4. Change log of governance decisions

Decisions are ADRs ([adr/README.md](adr/README.md)) and are logged in PROGRESS.md → Decisions.
