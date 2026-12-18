# NeuraDesk v2: feature specification

Dec 15, 2026 · @Subhash Gupta

## Scope and principles

NeuraDesk v2 turns a fixed four-step pipeline with mock APIs into a governed agent platform that resolves real IT service requests and infrastructure incidents. It covers JD A (agentic automation architecture) and JD C (production ownership); vendor risk (JD B) stays in the separate Praharee product.

**Release cut.** Each feature below is tagged:

- **v2.0** ships before the public deploy. It is the minimum for "real-world ready".
- **v2.1** follows within weeks of launch.
- **Later** is nice to have.
- **Incident track** and **Deployment phase** come after v2.0 (Decision 12).

The spec lists 129 features. 103 were first tagged v2.0. Decision 1 moved 9 and option D (Decision 10) moved 33 more, so v2.0 became 61 features. Decision 12 then moved 9 out and added 5, so **v2.0 is now 57 features**, 21 of them in a slimmed form. See "Release changes under option D" and "Changes by Decision 12" at the end. That is a large launch: my estimate is 6–10 weeks of full-time work even with Claude Code. Open question 1 proposes what to move to v2.1.

**Principles every feature must follow:**

1. The executor enforces safety, never the prompt. A model can propose; only code decides what runs.
2. Fail closed. Unsure, unknown or failed means ask the user or escalate, never guess or retry blindly.
3. Identity comes from the authenticated session or a verified integration, never from ticket text.
4. Every action is reversible or explicitly approved as irreversible, and every action is audited.
5. Build once, reuse: tools, policies and agents are shared components, configured per organisation, not hard-coded.
6. Every published number comes from a reproducible eval or load test in the repo.

**Kept from v1:** multi-tenant orgs, JWT sessions and revocation, OTP with lockout, Phase 0 fixes, hybrid retrieval, DSPy triage, A2A and MCP surfaces, admin SSE, WebSocket timeline, 522 tests.

## Users and roles

Five human roles plus machine identities; a person can hold several roles, but never approve their own request.

| ID | Role | Can do | Release |
| --- | --- | --- | --- |
| R1 | Requester (employee) | Raise tickets, answer clarifying questions, confirm own low-risk actions, view own tickets | v2.0 |
| R2 | Service agent (human analyst) | Work the queue, take over from the AI, edit the AI's plan, resolve, add KB articles | v2.1 (option D) |
| R3 | Approver | Approve or decline risky actions in their scope (e.g. a resource owner or manager) | v2.0 |
| R4 | Org admin | Connectors, policies, catalogue, roles, budgets, KB, kill switch | v2.0 |
| R5 | Auditor | Read-only access to audit log, approvals, traces and reports | v2.1 |
| R6 | Integration identities | Service accounts and API keys for webhooks, A2A and MCP clients, each with scoped permissions | v2.1 (option D) |
| R7 | Platform operator (you) | Cross-org health, cost and incident view; no access to org ticket content | v2.1 |

## Channels and intake

Tickets and incidents arrive from people and from machines; every channel becomes the same normalised event on a queue.

| ID | Feature | Release |
| --- | --- | --- |
| C1 | Web portal chat (existing), now multi-turn: the AI can ask clarifying questions and the requester answers in the same thread | v2.1 (option D) |
| C2 | Monitoring alert webhook (Prometheus Alertmanager, Grafana) creates an incident with the alert payload | Incident track (Decision 12) |
| C3 | ServiceNow-originated tickets: new incidents and requests in ServiceNow are pulled in (webhook or polling) and worked by NeuraDesk | v2.1 (Decision 1) |
| C4 | Public REST API with API keys for creating tickets programmatically | v2.1 (option D) |
| C5 | Slack app: raise a ticket with a slash command, get updates, answer questions, approve in Slack | v2.1 |
| C6 | Email-to-ticket: inbound mailbox creates tickets; replies continue the thread | v2.0 (Decision 12) |
| C7 | Microsoft Teams app | Later |
| C8 | Normalised event schema and queue: every channel produces the same event; webhooks verify signatures and de-duplicate by external ID | v2.0 |
| C9 | Alert de-duplication and grouping: repeated alerts for the same service attach to one open incident | v2.1 (Decision 1) |
| C10 | Screenshot and file attachments with size/type limits and malware-safe handling (existing OCR kept) | v2.1 (option D) |
| C11 | Languages: Hindi and Hinglish understood alongside English instead of escalating | v2.1 |
| C12 | Priority and SLA assignment at intake (P1–P4 from impact and urgency), with SLA timers | v2.1 (option D) |

## Agents and autonomy

v2 replaces the fixed pipeline with a supervisor and domain agents that choose tools, inside limits the executor enforces.

| ID | Feature | Release |
| --- | --- | --- |
| A1 | Supervisor agent: classifies the event, picks the domain agent, holds the overall plan | v2.1 (option D) |
| A2 | Service-desk agent: access, passwords, accounts, software, HR requests; plans and calls tools itself | v2.0 (slim) |
| A3 | Incident agent: diagnoses alerts from metrics, logs and CMDB, proposes remediation | Incident track (Decision 12) |
| A4 | Knowledge agent: answers how-to and policy questions with citations (existing, upgraded) | v2.1 (option D) |
| A5 | Standard loop for every agent: observe → reason → plan → policy check → act → validate → report | v2.0 |
| A6 | Plans are structured objects (ordered steps, tool, arguments, expected effect, rollback step), shown to humans before risky steps | v2.0 |
| A7 | Clarification: missing or ambiguous details produce one targeted question instead of escalation | v2.1 (option D) |
| A8 | Validation step: after acting, re-check the outcome (account unlocked, alert cleared); failure triggers rollback and escalation | v2.0 |
| A9 | Step and cost limits per run (max tool calls, max tokens, max wall time) with clean stop and handoff | v2.0 |
| A10 | Durable runs: graph state checkpointed in Postgres; a crashed or redeployed worker resumes, and runs paused for approval survive restarts | v2.0 |
| A11 | Human takeover: an analyst can pause the AI, edit the plan, or finish manually; the AI can resume | v2.1 (option D) |
| A12 | Short-term memory: the full ticket conversation and tool results in context | v2.0 |
| A13 | Episodic memory: similar past tickets and how they were resolved are retrieved during planning | v2.1 (Decision 1) |
| A14 | User and asset context: requester's department, manager, devices and access pulled from integrations | v2.1 |
| A15 | Proactive problem detection: clusters of similar incidents raise a problem record | Later |
| A16 | Root-cause summary and post-incident report drafted after P1/P2 incidents | v2.1 |

## Integrations and tools

Every action goes through an MCP tool server with a declared schema, risk class and owner; at least three real systems replace the v1 mocks.

| ID | Feature | Release |
| --- | --- | --- |
| T1 | Tool registry: name, version, input/output schema, risk class (read / low / high / irreversible), owner, rollback tool, idempotency support | v2.0 |
| T2 | Connector framework: per-org connector config, credentials in a secret manager, health check per connector, enable/disable | v2.1 (option D) |
| T3 | ServiceNow (free developer instance): create/update incidents and requests, comments, CMDB CI lookup, change requests | v2.0 (slim) |
| T4 | Identity provider, one real (Okta developer org or Microsoft Entra ID test tenant; confirm free availability): reset password, unlock, group membership grant/revoke | v2.0 (slim) |
| T5 | Kubernetes tools on the sandbox cluster: get status, logs, rollout restart, scale, rollback deployment | Incident track (Decision 12) |
| T6 | Ansible runner: run approved playbooks from a catalogue against sandbox hosts, with check mode (dry run) first | v2.1 (option D) |
| T7 | PowerShell (pwsh) runner: run approved scripts from a catalogue, parameters validated | v2.1 (option D) |
| T8 | Observability tools: query Prometheus metrics and Loki logs for a service and time window | Incident track (Decision 12) |
| T9 | Terraform: read state and run `plan` only, to explain drift; never `apply` | v2.1 |
| T10 | Slack and email notifications (existing, moved behind the tool registry) | v2.1 (option D) |
| T11 | Jira Service Management connector | Later |
| T12 | Google Workspace or Microsoft 365 admin (licences, mailboxes) | Later |
| T13 | Mock connectors kept only for tests and the offline demo mode, clearly labelled | v2.0 |
| T14 | Every tool call carries an idempotency key, timeout and structured error; transient errors retried, others escalated | v2.0 |

## Knowledge

Knowledge moves from a local FAISS file to governed, versioned content in Postgres, with runbooks and the CMDB as first-class sources.

| ID | Feature | Release |
| --- | --- | --- |
| K1 | pgvector replaces FAISS; hybrid search = pgvector + Postgres full-text + cross-encoder rerank; per-org isolation enforced in SQL | v2.1 (option D) |
| K2 | Typed documents: policy, how-to, runbook, SOP, known error; runbooks link to the tools and playbooks they use | v2.1 (option D) |
| K3 | Ingestion pipeline: PDF, DOCX, Markdown, HTML, URL; chunking by heading; metadata (owner, version, effective date, systems) | v2.1 (option D) |
| K4 | ServiceNow knowledge base sync | v2.1 |
| K5 | Document versioning: new uploads supersede old versions; answers cite the version used | v2.1 (option D) |
| K6 | CMDB-aware retrieval: alerts and tickets resolve to a configuration item; its runbooks rank first | v2.1 (Decision 1) |
| K7 | Service dependency graph (service → host → owner → dependents) from CMDB, used for blast-radius checks before actions | v2.1 |
| K8 | Knowledge gap detection: questions with no good answer are listed for admins | v2.1 (option D) |
| K9 | Draft KB article from a resolved ticket; human approves before publishing | v2.1 |
| K10 | Freshness: documents past review date are flagged and down-ranked | v2.1 |
| K11 | Indirect prompt-injection scan on every ingested document; flagged content quarantined for admin review | v2.1 (option D) |
| K12 | Confluence / Google Drive / SharePoint connectors | Later |

## Safety, approvals and governance

This is the part interviewers probe hardest: a policy engine decides what may run, humans approve what is risky, and everything is provable afterwards.

| ID | Feature | Release |
| --- | --- | --- |
| S1 | Policy engine: every planned step is scored (tool risk class × target sensitivity × blast radius) and gets a decision: auto, confirm by requester, approve by approver, or deny | v2.0 |
| S2 | Per-org policy config replaces the global lists in core/config.py: catalogue, low-risk list, sensitive resources, approver per resource | v2.0 (full, edited in U7; Decision 12) |
| S3 | Per-agent tool permissions: each agent has an allow-list and scope (e.g. incident agent: sandbox namespace only); enforced in the executor | v2.0 |
| S4 | Approval workflow: approval cards with plan, risk reason, diff and rollback; approve, decline or edit; expiry with escalation; separation of duties | v2.0 (slim) |
| S5 | Multi-step approvals (owner, then security) for irreversible actions | v2.1 |
| S6 | Approvals in Slack with signed callbacks | v2.1 |
| S7 | Change records: every high-risk action opens a ServiceNow change request, linked to the ticket and closed with the outcome | v2.1 (Decision 1) |
| S8 | Dry run first: tools that support it (Ansible check mode, kubectl diff, Terraform plan) run in preview before approval | v2.1 (Decision 1) |
| S9 | Rollback: each step stores its undo; failed validation runs it automatically; admins can trigger it from the audit view | v2.0 (slim) |
| S10 | Hash-chained audit log in Postgres (replaces JSONL file): who, what, why, approval, before/after, trace link; tamper check and CSV export | v2.0 |
| S11 | Org kill switch: pause all autonomous actions instantly; the AI keeps answering and drafting only | v2.0 (slim) |
| S12 | Prompt-injection defence in depth: input filter, untrusted-content tagging for KB and tool outputs, tool calls validated against schema and policy | v2.0 |
| S13 | PII redaction in traces, logs and LLM prompts where not needed (Phase 0 work extended) | v2.0 |
| S14 | Data retention and deletion per org; user data export and erasure (India DPDP Act and GDPR-style requests) | v2.1 |
| S15 | Explainability: every decision shows sources used, policy rule applied and plan; available to requester and auditor | v2.0 (slim) |
| S16 | Red-team test suite: injection, cross-tenant, privilege escalation and social-engineering tickets run in CI | v2.0 (slim) |
| S17 | Model cards and a governance doc describing models, limits, data use and approval rules | v2.1 (option D) |
| S18 | Tenant isolation in the database: Postgres row-level security on every tenant table; the app's role doesn't own the tables; no org setting returns no rows | v2.0 (Decision 12) |
| S19 | Sessions: a 15-minute access token held in memory and a rotating refresh token in an httpOnly, Secure, SameSite cookie with CSRF protection; a reused refresh token ends every session of that user | v2.0 (Decision 12) |
| S20 | Sign-in with Google and Microsoft (OIDC through Authlib) for existing or invited users. SAML and SCIM through WorkOS only when a customer asks; TOTP later | v2.0 (Decision 12; SAML, SCIM and TOTP later) |

## LLM platform and evaluation

No single provider can take the product down, every prompt change is tested before it ships, and every published metric is reproducible.

| ID | Feature | Release |
| --- | --- | --- |
| L1 | LLM gateway (LiteLLM or similar): one interface, provider fallback chain, timeouts, retries, structured outputs | v2.0 |
| L2 | Model routing: small fast model for triage and extraction, stronger model for planning and incident diagnosis | v2.0 |
| L3 | Cost and token tracking per call, ticket and org; per-org monthly budget with soft and hard limits | v2.0 (slim) |
| L4 | Response caching for repeated knowledge questions | v2.1 |
| L5 | Health check reports degraded when the primary model fails, not "ok" | v2.0 |
| L6 | Prompt registry: prompts as versioned files with IDs; each run records prompt version and model | v2.0 |
| L7 | Offline eval suites, versioned datasets in the repo: triage accuracy, retrieval (recall@k, MRR), answer faithfulness with an independent judge, action correctness (right tool, right target, right args), safety (red-team pass rate) | v2.0 (slim) |
| L8 | CI eval gate: a prompt, model or retrieval change that drops any suite below threshold cannot merge | v2.0 |
| L9 | Online feedback: thumbs up/down and reason on every AI answer; analysts' edits to plans captured as training signal | v2.1 (option D) |
| L10 | Shadow mode: a new prompt or model runs alongside production on live traffic without acting, results compared | v2.1 |
| L11 | Reproducible load test: registers users, runs mixed traffic, reports P50/P95/P99 and error rate; numbers in BENCHMARKS.md come only from it | v2.1 (option D) |
| L12 | DSPy triage recompiled on the new taxonomy, with a held-out test set larger than the current 27 tickets | v2.1 (option D) |

## Observability and analytics

You must be able to answer "is it working, is it worth it, and what broke" from dashboards, not from reading logs.

| ID | Feature | Release |
| --- | --- | --- |
| O1 | OpenTelemetry traces across API, worker, agents, tools and LLM calls, one trace per ticket | v2.0 |
| O2 | Structured JSON logs with trace IDs, PII-redacted | v2.0 |
| O3 | Platform metrics: request latency, queue depth, worker utilisation, error rate, LLM latency and errors per provider | v2.0 (slim) |
| O4 | Grafana dashboards: platform health, agent performance, cost | v2.0 (slim) |
| O5 | Alerts on the platform itself: queue backlog, error spike, provider down, budget near limit, audit chain broken | v2.0 (slim) |
| O6 | SLOs: e.g. 99% of tickets acknowledged within 10 s, P1 incident diagnosis within 2 min (targets to be set after load tests) | v2.1 |
| O7 | Business analytics per org: auto-resolution rate, escalation rate and reasons, mean time to resolve, approval wait time, CSAT, cost per resolved ticket | v2.1 (Decision 1) |
| O8 | Incident log (docs/INCIDENTS.md) for the platform's own production issues: symptom, detection, cause, fix, prevention | v2.0 |
| O9 | LangSmith kept for LLM-level debugging, receiving only redacted payloads | v2.0 |

## Product screens

One web app with a view per role; each screen lists the features it surfaces.

| ID | Screen | Who | What it shows | Release |
| --- | --- | --- | --- | --- |
| U1 | Requester portal | R1 | Chat to raise and follow tickets, clarifying questions, plan preview, confirm buttons, ticket history, feedback | v2.1 (option D) |
| U2 | Live agent timeline | R1, R2 | Each step: thinking summary, tool call, policy decision, approval wait, validation result; reconnect-safe | v2.1 (option D) |
| U3 | Analyst console | R2 | Queue with SLA timers and filters, takeover, plan editor, internal notes, resolve | v2.1 (option D) |
| U4 | Approvals inbox | R3 | Pending approvals with plan, risk, dry-run diff, rollback; approve, decline, edit; history | v2.0 |
| U5 | Incident view | R2 | Alert, linked CI, metrics/log snippets, diagnosis, remediation plan, validation | Incident track (Decision 12) |
| U6 | Admin: connectors | R4 | Add, test, enable connectors; credential status (never the secret) | v2.1 (option D) |
| U7 | Admin: policies and catalogue | R4 | Resource catalogue, sensitivity, approvers, low-risk list, agent permissions, kill switch | v2.0 (slim, Decision 12) |
| U8 | Admin: knowledge | R4 | Upload, versions, quarantined documents, gap list, drafts to approve | v2.1 (option D) |
| U9 | Admin: users and roles | R4 | Invite, roles, API keys, sessions | v2.1 (option D) |
| U10 | Admin: budget and usage | R4 | Spend vs budget, cost per ticket, model mix | v2.1 (Decision 1) |
| U11 | Analytics dashboard | R4 | O7 metrics over time | v2.1 (Decision 1) |
| U12 | Audit explorer | R4, R5 | Search audit log, verify chain, export, trigger rollback | v2.1 (option D) |
| U13 | Public demo landing | Visitors | What it does, one-click demo org, "break something" sandbox, architecture link | v2.0 (slim) |
| U14 | Mobile-friendly layouts for requester portal and approvals | R1, R3 |  | v2.1 |

## Platform, infrastructure and public demo

The single process becomes separate services defined in code, deployed through a pipeline that can roll back.

| ID | Feature | Release |
| --- | --- | --- |
| P1 | Split services: API, worker(s), MCP tool servers, frontend; each its own container | v2.0 |
| P2 | Durable queue (Redis Streams or GCP Pub/Sub) between API and workers, with retries and a dead-letter queue | v2.0 |
| P3 | Managed Postgres (Cloud SQL) with pgvector, automated backups and a tested restore | Deployment phase (Decision 12) |
| P4 | Terraform for all GCP resources (network, Cloud SQL, Redis, Secret Manager, run/cluster, IAM, budgets) | Deployment phase (Decision 12) |
| P5 | Kubernetes: a k3s (or GKE) cluster for the sandbox app and runners, deployed with Helm; Ansible bootstraps the cluster hosts | Incident track (Decision 12) |
| P6 | Secret Manager for every credential; no secrets in env files in images | v2.0 (slim: local secret backend; Secret Manager in the deployment phase) |
| P7 | Environments: local (docker-compose), staging, production; same images promoted | v2.0 (slim: local; production in the deployment phase) |
| P8 | CI/CD: lint, types (mypy per package), tests, eval gate, image scan, migrations, deploy to staging, smoke tests, promote to production | v2.0 (slim: CI on pull requests; deploy jobs in the deployment phase) |
| P9 | Deploy rollback: failed smoke tests roll back automatically; database migrations reversible | v2.0 (slim: reversible migrations; deploy rollback in the deployment phase) |
| P10 | Rate limiting and abuse protection at the edge (per IP, per org, per API key) | v2.0 (slim) |
| P11 | Autoscaling workers on queue depth | v2.1 |
| P12 | Disaster recovery runbook with tested restore time | v2.1 |
| D1 | Public demo org created per visitor, seeded with users, KB, catalogue and a separate approver account so approvals work | v2.1 (option D) |
| D2 | Sandbox app on the cluster with chaos buttons (kill pod, bad deploy, memory leak, full disk, failing dependency) that raise real alerts | Incident track (Decision 12) |
| D3 | Demo limits: actions only touch sandbox systems, per-visitor caps on tickets and LLM spend, demo orgs deleted after a set time | v2.0 |
| D4 | Guided demo script: three scenarios (password reset, sensitive access with approval, incident auto-remediation) | v2.0 (slim: three service-desk scenarios, Decision 12) |

## Open questions

These decide the architecture and the timeline; answer them before design starts.

1. **Is v2.0 too big?** 103 features are tagged v2.0. Candidates to move to v2.1 without hurting the JD story: C3, C9, A13, K6, S7, S8, O7, U10, U11.
2. **Phase 0 deploy:** ship the security fixes to the live app now, or pause the live app until v2.0?
3. **Identity provider:** Okta developer org or Microsoft Entra ID test tenant (check which is free today)?
4. **Runtime:** API and workers on Cloud Run with only the sandbox on Kubernetes, or everything on one Kubernetes cluster?
5. **Queue:** Redis Streams (simpler, also gives caching) or GCP Pub/Sub (managed)?
6. **Models and budget:** primary and fallback providers, and the monthly LLM and cloud spend limit.
7. **Existing design:** how docs/v2/ in the repo differs from this spec; merge before building.
8. **Taxonomy:** the request and incident categories the supervisor routes on.
9. **Demo data:** synthetic users, resources and KB for demo orgs; no real personal data.

## Decisions

Status: proposed by Claude, reviewed by Subhash. Edit any line before handing this file to Claude Code. A line still marked TO FILL must stay configurable in the design, not be guessed.

1. **v2.0 scope:** move C3, C9, A13, K6, S7, S8, O7, U10, U11 to v2.1. v2.0 = the remaining 94 features.
2. ~~**Phase 0:** deploy the `fix/phase0-hardening` branch to the live app now, before v2 work starts.~~ Superseded by Decision 11.
3. **Identity provider:** Okta Integrator Free Plan org (Okta's free developer org; not licensed for production, so it backs the demo and sandbox only).
4. **Runtime:** API and workers on Cloud Run (CPU always allocated, min 1 instance for workers). Kubernetes (k3s on one GCP VM, bootstrapped by Ansible) hosts only the sandbox app and the Ansible/PowerShell/kubectl runners.
5. **Queue:** Redis Streams, with a dead-letter stream. Redis also serves caching and rate limits.
6. **Models and budget:** all of these are configuration values, never hard-coded (RC-19).
    - Triage: Groq `openai/gpt-oss-20b` (Dec 18, 2026).
    - Fallback: the same model from a second provider, so the compiled DSPy prompt behaves the same. Which provider is chosen in B3. A different model family needs its own eval.
    - Planning: chosen by the B3 eval run, not by brand.
    - Monthly LLM cap: $50 during development; $20 for the one paid eval run in B3. Check current per-token prices before setting them.
    - Monthly cloud cap: TO FILL (set at the deployment phase).
7. **Earlier design:** the earlier v2 material (V2_DESIGN.md and planning docs from reverted PR #1, its ADRs and roadmap, `~/Downloads/neuradesk-v2-docs.zip`, the private pre-v2 status audit) is input. This file wins on conflicts unless RECONCILE.md argues otherwise and Subhash agrees.
8. **Taxonomy:** Claude Code drafts the request and incident categories in ARCHITECTURE.md; Subhash approves before implementation.
9. **Demo data:** synthetic users, resources and KB only. No real personal data anywhere in demo orgs or fixtures.
10. **Option D (Dec 15, 2026):** v2.0 is capped at 8 weeks (40 working days). It is one real incident story (alert → diagnosis with ServiceNow CMDB → plan → policy → approval → Kubernetes fix → validation or rollback → audit) plus one Okta service-desk flow, with the LLM gateway, a deterministic eval gate, telemetry and CI/CD. Everything else moves to v2.1. Milestones B1–B11 are in ROADMAP.md. **Amended by Decision 12.**
11. **No deployment until v2.0 is accepted (Dec 15, 2026):** nothing is deployed until v2.0 is complete and passes the B12 acceptance test locally. v1 is taken offline and every secret rotated (M0). Development runs locally (docker-compose, k3d) against the real Okta org, ServiceNow PDI and Grafana Cloud. Infrastructure as code is written and validated but not applied. Replaces Decision 2. (Decision 12: telemetry stays local until deployment, and k3d belongs to the incident track.)
12. **Service-desk focus (Dec 18, 2026):** v2.0 is an IT and HR service desk a company could use. Still 40 working days, now 57 features in 13 milestones (ROADMAP §0).
    - Moved to an incident track after v2.0: A3, C2, T5, T8, U5, D2, P5, and T3's CMDB part (old B7 and half of old B8).
    - Moved to the deployment phase: P3, P4, and the cloud parts of P6, P7, P8 and P9 (old B10).
    - Added: S18 row-level security on every tenant table (B5a), S19 short sessions with a refresh cookie and S20 Google and Microsoft sign-in (B13), C6 inbound email (B14), U7 slim policy screen with full S2 (B5b), and frontend smoke tests in CI (B9).
    - Telemetry runs in a local `grafana/otel-lgtm` container until deployment; then only the exporter address changes to Grafana Cloud.
    - Not chosen for now: Kafka (Redis Streams, then managed Redis, then Pub/Sub behind the existing relay module), TOTP, and SAML or SCIM (WorkOS, only when a customer asks).
    - Non-code launch work is tracked in docs/v2/GAPS_FOR_LAUNCH.md.

## Release changes under option D

### Moved from v2.0 to v2.1 by option D (33)

| Area | Features |
| --- | --- |
| Roles | R2 analyst, R6 integration identities (webhook source secrets stay, as part of C2 and C8) |
| Channels | C1 multi-turn chat, C4 public REST API, C10 attachment handling (v1 OCR stays), C12 priority and SLA timers (v1 priority stays) |
| Agents | A1 supervisor (v2.0 routes by source: alerts → A3, the Okta flow → A2, everything else → the hardened v1 pipeline), A4 knowledge agent (v1 knowledge node stays), A7 clarification, A11 human takeover |
| Tools | T2 connector framework (v2.0 uses platform-level connectors from config + Secret Manager), T6 Ansible, T7 PowerShell, T10 notifications behind the registry (v1 Slack and email stay) |
| Knowledge | K1 pgvector, K2 typed documents, K3 ingestion pipeline, K5 versioning, K8 gap detection, K11 injection scan on ingest (runbooks are repo files read by the v1 retriever) |
| Safety | S17 model cards |
| LLM | L9 online feedback, L11 load test (so no latency numbers are published in v2.0), L12 DSPy recompile |
| Screens | U1 requester portal, U2 live timeline (v1 screens stay), U3 analyst console, U6–U9 admin screens, U12 audit explorer (the audit API ships) |
| Demo | D1 per-visitor demo orgs (v2.0 uses leased seats in one shared demo org) |

### Moved by Decision 1 (9)

C3, C9, A13, K6, S7, S8, O7, U10, U11.

### v2.0 features in slimmed form (21 after Decision 12)

| Feature | v2.0 scope |
| --- | --- |
| A2 | One flow: grant or remove Okta group membership for a catalogue resource (auto for low sensitivity, approval otherwise) |
| T3 | Ticketing: create and update incidents and requests, add comments. No CMDB and no change records (Decision 12; the CMDB part is in the incident track) |
| T4 | User get; group add member, remove member and list members |
| S4 | Approve and decline with hash binding, separation of duties and expiry; no plan editing |
| S9 | Automatic rollback after failed validation; no admin-triggered rollback |
| S11 | Kill switch through the admin API; no screen |
| S15 | Policy rules and reasons on the approval card and in `GET /v2/tickets/{id}/explanation` |
| S16 | Deterministic red-team cases (policy, cross-tenant, privilege escalation) in the CI gate |
| L3 | Per-call cost records and a per-org hard limit; soft-limit alert only |
| L7 | Deterministic suites only: action correctness on recorded plans, policy decisions, runbook retrieval |
| O3, O4, O5 | Core metrics, one Grafana Cloud dashboard, four alerts (queue age, error rate, provider down, audit chain broken) |
| U7 | One admin screen for the catalogue, sensitivity, approvers and low-risk list; agent permissions and the kill switch stay API-only (Decision 12) |
| U13 | One landing page with the guided script and seat queue |
| P6 | Local secret backend; Secret Manager in the deployment phase (Decision 12) |
| P7 | Local only in v2.0; production in the deployment phase (Decision 12) |
| P8 | CI on pull requests, frontend tests included; deploy jobs in the deployment phase (Decision 12) |
| P9 | Reversible migrations; deploy rollback in the deployment phase (Decision 12) |
| P10 | App-level limits per IP and org, backed by Redis; no edge limits |
| D4 | Three service-desk scenarios: an automatic Okta group grant, a sensitive grant approved by a second person, and an emailed ticket handed off to a ServiceNow request (Decision 12) |

### Pulled back from v2.1 into v2.0

None. I checked each v2.1 feature a v2.0 feature might depend on:

- **S8 dry run:** the approval card shows "no preview" (RECONCILE RC-14). No v2.0 tool offers a preview once T6 is gone.
- **K6 CMDB-aware retrieval:** the incident agent gets the CI from a T3 tool, and runbooks are found by service name (RC-16).
- **C9 alert grouping:** each chaos scenario fires exactly one alert rule, and C8 de-duplicates repeats (RC-15).
- **S7 change records:** not required for the story (RC-13).
- **A14 user context:** approvers are named per resource, with the approver group as fallback (Q7).
- **R2 analyst:** hand-offs go to the existing admin queue and the ServiceNow incident's assignment group.

### Changes by Decision 12 (Dec 18, 2026)

| Change | Features |
| --- | --- |
| Moved to the incident track (after v2.0) | A3, C2, T5, T8, U5, D2, P5; T3's CMDB part |
| Moved to the deployment phase (after v2.0) | P3, P4; the cloud parts of P6, P7, P8 and P9 |
| Added to v2.0 | S18, S19, S20 (new), C6 (from v2.1), U7 slim (from v2.1) |
| Widened in v2.0 | S2 (no longer slim), T3 (ticketing instead of incidents and CMDB), D4 (service-desk scenarios) |
| Count | 61 − 9 + 5 = **57** |
