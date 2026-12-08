# NeuraDesk v2: product design and upgrade plan

> Source of truth for the v2 upgrade. Written 2026-12-08.
> Where this file and the repo disagree on facts about today's code, the repo wins; where they
> disagree on target design, this file wins until an ADR changes it.
> Amended 2026-12-08 (Phase 0-B, owner decisions): 5 roles, conditional keyword-search switch (ADR-0003),
> k3s on a GCP VM (ADR-0008); Phase 1 MVP scope with a minimal ServiceNow incident server, Ansible/PowerShell
> and the Postgres checkpointer required by the Phase 2 gate. Decision log: PROGRESS.md > Decisions.

## 1. Product

NeuraDesk v2 upgrades the existing NeuraDesk (multi-agent IT/HR ticket platform) into one governed
agent platform (the **shared core**) with two **domain packs** built on it. One product serves three
use cases:

- **Infrastructure operations:** alerts and IT requests are diagnosed, fixed with human approval, and validated. The core is built once and reused by every pack.
- **Third-party (vendor) risk:** vendor documents become a cited, reviewer-approved risk report, with governance controls built in.
- **Production operation:** the platform runs live in public, and real incidents are fixed and written up.

Existing agents, RAG, confirmation gate, auth, frontend and tests move into the core and packs;
nothing is rebuilt from scratch, and employee tickets stay as one entry point of the Ops pack.

| Part | What it does | Who uses it publicly | Use case |
|---|---|---|---|
| Shared core | Agent runtime, MCP tool registry, RAG + knowledge graph, policy engine, human approval, memory, audit, evals, LLM gateway | Both packs (and any future pack) | All |
| Ops pack | Monitoring alert or employee ticket → ServiceNow incident → runbook RAG → agent plan → risk check → approval → Ansible / kubectl / PowerShell fix → validation → audit | Visitors break a live sandbox app ("break something" button) and watch the agent fix it; existing employee ticket flow | Infrastructure operations, production operation |
| Vendor-risk pack | Upload vendor documents (SOC 2 report, security questionnaire, contract) → extraction → knowledge graph → multi-agent risk assessment with citations → reviewer approval → report + expiry monitoring | Startups and small teams doing vendor security reviews | Vendor risk, production operation |

Build order: core + Ops pack first (closes the most gaps), Vendor pack second.

## 2. Architecture

```mermaid
flowchart TD
  subgraph Triggers
    A1[Monitoring alert<br/>Alertmanager webhook]
    A2[ServiceNow / CMDB<br/>incidents, CIs, changes]
    A3[Users - web UI<br/>tickets, uploads, approvals]
  end
  A1 --> BUS
  A2 --> BUS
  A3 --> BUS
  BUS[API + event bus<br/>FastAPI, Redis Streams, background worker]
  BUS --> OPS[Ops pack<br/>IT incidents + tickets: diagnose, fix, validate]
  BUS --> VEN[Vendor-risk pack<br/>documents to reviewed risk report]
  subgraph CORE[Shared core - reusable by every pack]
    C1[Orchestrator<br/>LangGraph agents]
    C2[RAG + graph<br/>pgvector, Neo4j]
    C3[Memory<br/>short, episodic, KB]
    C4[LLM gateway<br/>LiteLLM routing]
    C5[Guardrails<br/>policy, risk, scopes]
    C6[Human approval<br/>pause, approve, edit]
    C7[Executor - MCP<br/>Ansible, pwsh, k8s]
    C8[Audit + evals<br/>hash chain, CI gate]
  end
  OPS --> CORE
  VEN --> CORE
  CORE -->|runs on and acts on| INFRA
  subgraph INFRA[Infrastructure]
    I1[Sandbox app<br/>k3s, Prometheus]
    I2[Data stores<br/>Postgres, Redis, Neo4j]
    I3[Observability<br/>Grafana, LangSmith]
    I4[Infra as code<br/>Terraform, Ansible]
  end
```

Rules: packs hold only domain logic; every pack calls the same core services; nothing in the core
knows which pack is calling; packs never import each other.

## 3. Flow 1: Ops pack, alert to validated fix

1. **Trigger.** Visitor clicks a chaos button (kill pod, fill disk, bad config, memory leak, expired cert) on the sandbox app. Prometheus fires an alert; Alertmanager posts a webhook. Employee tickets from the web UI enter the same way.
2. **Event bus.** The webhook lands on a queue (Redis Streams). A worker picks it up; nothing runs inside the HTTP request.
3. **ITSM.** The orchestrator opens an incident in ServiceNow (free Personal Developer Instance) and reads the affected configuration item from its CMDB.
4. **Context.** The context builder pulls metrics and recent logs (Grafana / Loki), runbook and SOP chunks (RAG over pgvector), and similar past incidents (episodic memory).
5. **Domain agent.** The Ops agent (LangGraph: observe → reason → act → validate) diagnoses the cause and proposes a plan: an ordered list of tool calls with expected effects.
6. **Policy check.** The policy engine scores each step: read-only = auto; restart = low; config change, scale-down or delete = high. It also checks the agent's permission scope and blocks anything outside it.
7. **Human approval.** High-risk steps pause the graph and show an approval card in the UI (plan, risk, diff, rollback step). Approve, edit or reject; the decision and approver are recorded.
8. **Executor.** Approved steps run through MCP tool servers: Ansible playbooks, kubectl, PowerShell (pwsh) runbook scripts. Each step has a timeout and a defined rollback.
9. **Validation.** A validation step re-checks the metrics that fired the alert. Not recovered → roll back and escalate to a human with full agent state.
10. **Close.** Ticket resolved with a summary, audit entry written (hash-chained), dashboard updated (time to resolve, tokens, cost), and the incident saved to episodic memory.

Public demo limits: rate-limited chaos buttons, sandbox namespace only, one incident at a time per visitor.

## 4. Flow 2: Vendor-risk pack, documents to reviewed report

1. **Intake.** User creates a vendor and uploads documents (SOC 2 report, security questionnaire, contract, privacy policy) as PDF or DOCX.
2. **Ingestion.** Parse, chunk, embed into pgvector; every chunk keeps document, page and version (provenance).
3. **Metadata extraction.** An extraction agent fills a typed schema: services, data types handled, certifications and expiry dates, subprocessors, breach-notice terms, liability cap. Each field cites its source page.
4. **Knowledge graph.** Facts go into Neo4j: Vendor → provides → Service → processes → DataType; Vendor → uses → Subprocessor; Vendor → holds → Certification. Shared subprocessors across vendors show up as concentration risk.
5. **Multi-agent assessment.** A supervisor runs three specialist agents in parallel (security controls, data privacy, contract terms). Each scores findings and cites clauses; a claim verifier blocks any finding without a source.
6. **Reviewer approval.** The risk report waits for a human reviewer, who accepts, overrides (reason required) or asks for re-assessment. Overrides feed the eval set.
7. **Output.** Approved report with risk tier, findings and citations; export to PDF. Follow-up questions in a chat copilot grounded on the vendor's documents and graph.
8. **Monitoring.** A scheduled job (event-driven) flags certifications near expiry and re-assessment due dates, and notifies the owner.

Privacy rule for public users: uploads are deleted after a set retention period, and the sign-up screen says so.

## 5. Tech stack

Every choice maps to a capability the product needs. Check current free-tier limits before committing.
Existing NeuraDesk choices are kept unless a row says otherwise.

| Layer | Technology | Capability |
|---|---|---|
| Language / API | Python 3.11, FastAPI, Pydantic v2 (existing) | Python, REST APIs |
| Agents | LangGraph (Postgres checkpointer for pause/resume) | Agent framework, orchestration, multi-agent |
| Prompt optimisation | DSPy (existing triage classifier) | Prompt engineering |
| Tools | MCP servers: servicenow, ansible, kubernetes, powershell, knowledge, observability (existing read-only MCP server becomes `knowledge`) | MCP, tool calling, reusable components |
| LLM gateway | LiteLLM: model routing (small model for triage, large for planning), caching, fallback chain, per-request cost | Cost optimisation, enterprise AI platform |
| Models | Groq (current default) and Claude, both behind LiteLLM; open embeddings model | LLM apps |
| Relational + vector | PostgreSQL 16 + pgvector (replaces FAISS; FAISS may stay as a local/offline fallback behind the same interface); keyword search stays BM25 behind the retriever interface and moves to Postgres full-text only if the retrieval eval is not worse (ADR-0003); cross-encoder rerank | Vector DB (PGVector), SQL, hybrid RAG |
| Migrations | Alembic (existing) | Rollback, change management |
| Knowledge graph | Neo4j (AuraDB free tier) | Knowledge graphs |
| Events / cache | Redis Streams + Redis cache | Event-driven automation |
| ITSM / CMDB | ServiceNow Personal Developer Instance (real REST API), replacing mocked ITSM endpoints; mocks remain for tests | ITSM / CMDB integration |
| Monitoring source | Prometheus + Alertmanager on the sandbox | Monitoring-tool integration |
| Observability | OpenTelemetry → Grafana (metrics, Loki logs, Tempo traces); LangSmith for LLM traces (existing) | Observability |
| Prompt governance | Prompts as versioned files in the repo, eval gate on change | Model / prompt governance |
| Evals | RAGAS + custom golden sets (pytest), run in CI as a gate | Agent / RAG evaluation |
| Frontend | React + TypeScript + Vite + Tailwind (existing NeuraDesk frontend), shadcn/ui | Enterprise UI framework |
| Auth | Existing JWT/OTP auth, multi-tenant orgs; 5 roles: member (employee/requester, existing), viewer, operator, approver, admin (existing) | Identity, RBAC |
| Secrets | GCP Secret Manager + External Secrets Operator | Secrets management |
| Runtime | Docker; k3s on a GCP VM (GKE Autopilot is the upgrade path, ADR-0008); Helm charts | Kubernetes, containers |
| IaC / config | Terraform (all GCP resources); Ansible (VM bootstrap, hardening, remediation playbooks) | Terraform, Ansible |
| Scripts | PowerShell 7 (pwsh) runbook scripts in the executor | PowerShell |
| CI/CD | GitHub Actions: lint (ruff, mypy), tests, eval gate, image scan (Trivy), Helm deploy with automatic rollback | CI/CD, rollback |

## 6. Governance, security and deployment

| Standard | Mechanism in NeuraDesk v2 |
|---|---|
| Code management, version control | Monorepo, protected `main`, PR review (Claude Code as reviewer + owner), conventional commits |
| Testing | Unit + integration tests (pytest, Vitest), coverage gate in CI |
| Security | OWASP LLM Top 10 checklist, prompt-injection filter on user and retrieved text, input/output validation, Trivy image scan |
| Credentials / secrets | No secrets in code or in git; Secret Manager → Kubernetes secrets; gitleaks in pre-commit |
| AI guardrails | Policy engine (risk scoring, deny-lists), claim verifier for answers, output schemas |
| Agent permissions | Each agent has a tool allow-list and scope (sandbox namespace only); the executor enforces it, not the prompt |
| Audit logging | Append-only audit table, each row hashed with the previous row's hash; viewable in UI (replaces JSON-lines log; keep PII redaction) |
| Change management | Every high-risk action = ServiceNow change record + approval before execution |
| Rollback | Per-action rollback step; Helm `--atomic` deploys; reversible Alembic migrations |
| Model / prompt governance | Prompts as versioned files; model card per pack; prompt change must pass eval gate |
| Production deployment | staging → prod namespaces; deploy only from green `main`; smoke tests after deploy |
| Automation ownership | `CODEOWNERS`; each MCP server and playbook has an owner and a README |
| Reusable code libraries | Shared core package; packs may only call core, never each other |
| Explainability | Citations on every finding; reasoning trace link from UI to LangSmith |

## 7. Capability coverage

Out of scope: Azure and hybrid cloud (one cloud only).

| Gap today | Closed by |
|---|---|
| Real (not mocked) enterprise integration | ServiceNow PDI incidents, CMDB and change records |
| Managed vector DB | pgvector |
| Knowledge graph | Neo4j vendor graph |
| Runbooks / SOPs / CMDB knowledge | Ops pack runbook RAG + CMDB lookup |
| Reusable agent framework, reusable AI services | Core package used by both packs; MCP tool servers |
| Observe → reason → act → validate | Ops agent graph with explicit validation node |
| Agent memory strategy | Short-term (checkpointer), episodic (past incidents), semantic (KB) |
| Agent permissions | Tool allow-lists enforced by executor |
| Model / prompt governance, model risk docs | Versioned prompts, eval gate, model cards |
| Change management, rollback | ServiceNow change records, per-action rollback, Helm atomic deploys |
| Secrets, identity, RBAC | Secret Manager, encrypted per-org credentials, auth + 5 roles |
| Enterprise security | OWASP LLM Top 10 checklist, injection filter, threat model doc |
| Monitoring dashboards, cost optimisation | Grafana dashboard, LiteLLM routing + caching, cost per request |
| Monitoring-tool and event-driven integration | Alertmanager webhook → Redis Streams worker; scheduled expiry checks |
| Terraform, Ansible, PowerShell | IaC for all infra, Ansible bootstrap + playbooks, pwsh runbooks |
| Kubernetes | k3s on a GCP VM + Helm (ADR-0008) |
| Frontend | Existing React app, extended |
| Incident write-ups | `docs/INCIDENTS.md`: every real production bug, root cause, fix |
| Real users, not a POC | Public sandbox + vendor-risk tool, usage analytics |

## 8. Repository: target layout

Target layout. Migrate one folder at a time, never all at once; keep re-export shims at old paths
until all imports move. Existing folder names (`frontend/`, `infra/`, `tests/`) are kept.

```text
neuradesk/
├── CLAUDE.md  PROGRESS.md  README.md  LICENSE  SECURITY.md  CODEOWNERS
├── .env.example  .gitignore  .pre-commit-config.yaml  Makefile  docker-compose.yml  pyproject.toml
├── .claude/settings.json  .claude/commands/  .claude/agents/
├── docs/  (PRD, ARCHITECTURE, DATA_MODEL, TECH_STACK, USER_WORKFLOWS, DEV_WORKFLOW, API,
│          INFRA, GOVERNANCE, THREAT_MODEL, EVALS, INCIDENTS, V2_DESIGN, V2_ROADMAP,
│          model-cards/, adr/)
├── core/            # shared: runtime, policy, approval, memory, audit, rag, kg, llm gateway client, types, registry
├── packs/ops/       # Ops pack: agents, prompts, registry entries, tool wiring (today's agents/ moves here)
├── packs/vendor/    # Vendor-risk pack
├── api/  worker/    # FastAPI app; background worker
├── mcp_servers/     # servicenow, ansible, kubernetes, powershell, knowledge, observability
├── frontend/        # React app (own CLAUDE.md)
├── prompts/         # versioned prompt files
├── evals/           # datasets, runners
├── sandbox/         # demo app + chaos endpoints + alert rules
├── infra/terraform/  infra/ansible/  infra/helm/  infra/pwsh/  infra/Dockerfile
├── alembic/  tests/  scripts/
└── .github/workflows/  (ci.yml, evals.yml, deploy.yml)
```

## 9. Build plan

Phases 0–2 take about 3–4 weeks full-time (an estimate). Each phase ends with a gate. Task-level scope lives in V2_ROADMAP.md.

1. **Phase 0: audit and foundation (2–3 days).** Audit repo against this design; groundwork G1–G12 from V2_ROADMAP.md; design docs written (PRD, ARCHITECTURE, DATA_MODEL, etc.); numbers reconciled; live demo fixed or taken down. Gate: `make dev` and `make test` work on a clean clone; every doc number comes from a command.
2. **Phase 1: core + Ops pack, local (about 2 weeks).**
   - **MVP:** core types and registry, event bus and worker, policy engine, approval pause/resume with an approval card, MCP executor with Kubernetes and observability servers, a **minimal ServiceNow MCP server** (create, update and resolve incidents against a PDI; mocks kept for tests), runbook RAG on the current retriever, the incident graph (observe → reason → act → validate → rollback), sandbox app with chaos buttons, and an ops eval runner.
   - **Phase 1.5 (after the gate):** hash-chained audit, pgvector, LiteLLM gateway, versioned prompts, Ansible and PowerShell executors, full ServiceNow (CMDB, change records), Postgres checkpointer by default, frontend router with Vitest and shadcn/ui, Playwright, and the CI eval gate.
   - **Gate:** 5 chaos scenarios resolved end to end locally, each opening and closing a real ServiceNow PDI incident; eval suite above threshold.
3. **Phase 2: production (about 1 week).** Terraform for GCP, Ansible bootstrap, k3s on a GCP VM + Helm (ADR-0008), Secret Manager, roles, Grafana + LangSmith dashboards, deploy pipeline with rollback, public URL with rate limits. Gate: live; a deploy rolled back once on purpose; first entries in INCIDENTS.md; Ansible and PowerShell executors in use (at least one remediation each runs through the executor); Postgres checkpointer has replaced the in-memory one (a pending approval survives a restart).
4. **Phase 3: Vendor-risk pack (about 2 weeks).** Ingestion, extraction, Neo4j graph, multi-agent assessment, reviewer flow, report export, expiry monitoring. Gate: 10 real vendor document sets assessed; reviewer override rate tracked.
5. **Phase 4: run it (ongoing).** Get users, watch dashboards, fix real issues, log every incident, tune cost.

Daily loop with Claude Code: read PROGRESS.md → next unchecked task → plan mode → review plan → tests first → code → review diff → update PROGRESS.md and ROADMAP → commit. The owner runs `terraform apply` and production deploys, never Claude Code.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Scope too large for the time available | Phase 2 is a complete, usable release on its own; the Vendor pack can stay in progress |
| Cloud and LLM bills from public traffic | GCP budget alert, per-IP rate limits, small model for triage, response cache, daily token cap |
| No real users | Sandbox demo needs no sign-up; share write-ups; track visitors and runs honestly |
| Abuse of chaos buttons or uploads | Sandbox isolated in its own namespace, file size/type limits, upload retention, injection filter |
| Free tiers change (ServiceNow PDI, Neo4j Aura, LangSmith) | Verify before building; keep each behind an interface |
| Code the owner can't maintain | Review every diff; the owner must be able to explain every component |
| Docs drift from what is actually live | Docs describe only what's live and mark everything else (planned); PowerShell and Ansible usage is real but small |