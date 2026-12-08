# NeuraDesk v2 — Product Requirements

> Status: Draft for Phase 0 (2026-12-08). Source of truth for target design: [V2_DESIGN.md](V2_DESIGN.md).
> Anything not built today is marked **(planned)**. Anything that exists is cited as `path:line`.
> Phases follow V2_ROADMAP.md after the Phase 0-B re-scope (1 = Phase 1 MVP, 1.5 = Phase 1.5 / backlog).
> Numbers are never written here by hand: see the metrics snapshot in [../PROGRESS.md](../PROGRESS.md).

## 1. Problem

Two kinds of operational work are repetitive, high-stakes, and badly served by chat-only AI:

1. **IT operations.** An alert fires or an employee raises a ticket. Someone has to read a runbook,
   find the affected system, decide on a fix, get it approved if it is risky, run it, check it worked,
   and write it up. Most of that is routine; the expensive mistakes are in the risky steps.
2. **Third-party (vendor) risk review.** A team must read SOC 2 reports, questionnaires and contracts,
   extract facts, judge risk, cite evidence, and re-check when certifications expire. It is slow,
   and unsupported claims are worse than no answer.

Both need the same things underneath: grounded retrieval, an agent that plans, a policy check,
a human approval step for risky actions, an audit trail, evaluation, and cost control.
NeuraDesk v1 already has several of these for IT/HR tickets (see [V2_ROADMAP.md §2](V2_ROADMAP.md)).
v2 extracts them into a **shared core** and builds two **domain packs** on it.

## 2. Personas

| # | Persona | Role in app | What they want | Today |
|---|---|---|---|---|
| P1 | **IT employee** (requester) | `member` | Get a password reset, access, leave or incident handled without waiting; see status | Exists: ticket form, live timeline, history (`frontend/src/components/TicketForm.tsx`, `AgentTimeline.tsx`, `TicketHistory.tsx`) |
| P2 | **Ops engineer / approver** | `operator`, `approver` (planned) | See incidents, review the agent's plan, approve/edit/reject risky steps, trust the rollback | Partial: a requester can confirm their *own* destructive action (`api/main.py:596`); no separate approver |
| P3 | **Vendor-risk reviewer** | `approver` (planned) on Vendor pack | Upload vendor docs, get a cited risk report, override with reason, track expiries | Missing (planned, Phase 3) |
| P4 | **Org admin** | `admin` | Invite members, set roles, upload knowledge, configure integrations, view audit | Exists in part: members, invites, KB, comments, live feed (`api/admin.py`, `api/org.py`, `frontend/src/components/AdminDashboard.tsx`) |
| P5 | **Public demo visitor** | none (anonymous) or `viewer` (planned) | Break a sandbox app and watch the agent fix it, safely, without signing up | Missing (planned, Phase 2). Today's public Cloud Run demo is reported broken (see PROGRESS.md Blockers) |

Roles: five roles — `member` (unchanged, P1), plus `viewer`, `operator`, `approver`, `admin`.
This deviates from V2_DESIGN.md §5 ("4 roles"); decision recorded in PROGRESS.md.

## 3. User journeys

### P1 IT employee — ticket (Flow 1b, exists today)

```mermaid
journey
  title IT employee raises a ticket
  section Submit
    Sign in (OTP on first login): 3: Employee
    Type request or attach screenshot: 4: Employee
  section Agent works
    Watch live timeline (triage, knowledge, action): 4: Employee
    Confirm a destructive action if asked: 3: Employee
  section Outcome
    Read resolution or escalation reason: 4: Employee
    Check history later: 4: Employee
```

### P2 Ops engineer / approver — alert to validated fix (Flow 1, planned)

```mermaid
journey
  title Approver handles an alert-driven incident (planned)
  section Notified
    Incident opened in ServiceNow + NeuraDesk: 3: Approver
  section Review
    Read diagnosis, plan, risk score, rollback: 4: Approver
    Approve, edit or reject high-risk step: 4: Approver
  section Close
    See validation result (metrics recovered): 5: Approver
    Read audit entry and change record: 4: Approver
```

### P3 Vendor-risk reviewer (Flow 2, planned)

```mermaid
journey
  title Reviewer assesses a vendor (planned)
  section Intake
    Create vendor, upload SOC 2 / questionnaire / contract: 3: Reviewer
  section Assessment
    Read extracted facts with page citations: 4: Reviewer
    Read findings from 3 specialist agents: 4: Reviewer
  section Decision
    Accept or override (reason required): 4: Reviewer
    Export PDF, get expiry reminders: 5: Reviewer
```

### P4 Org admin

```mermaid
journey
  title Org admin sets up and runs the org
  section Setup (exists)
    Create org at sign-up: 4: Admin
    Invite members, set roles: 4: Admin
    Upload policy documents: 4: Admin
  section Operate
    Watch live ticket feed (exists): 4: Admin
    Resolve or comment on escalations (exists): 4: Admin
    View audit log and cost dashboard (planned): 3: Admin
```

### P5 Public demo visitor (planned)

```mermaid
journey
  title Visitor tries the sandbox (planned)
  section Break
    Open public page, no sign-up: 5: Visitor
    Click a chaos button (rate-limited): 4: Visitor
  section Watch
    See alert, plan, approval (auto for low risk), fix: 5: Visitor
    See validation + time to resolve + cost: 5: Visitor
```

## 4. Features per part

| Part | Feature | MVP / Later | Phase | Status |
|---|---|---|---|---|
| Core | Agent runtime (LangGraph) with typed state | MVP | 1 | Exists for tickets (`agents/graph.py:81`); generalise |
| Core | Pack registry (categories, intents, risk, tools) | MVP | 1 | Missing (planned); today hardcoded in 6+ places (V2_ROADMAP §3b) |
| Core | Hybrid RAG (dense + lexical + rerank) | MVP | 1 | Exists on FAISS (`rag/retriever.py:42`); move to pgvector (planned) |
| Core | Policy engine (risk score, scope, deny-list) | MVP | 1 | Partial: destructive set + pre-action gates (`agents/action_node.py:23`, `:474`, `:532`) |
| Core | Human approval (pause/approve/edit/reject) | MVP | 1 | Partial: confirm/cancel by requester (`api/main.py:596`, `:640`) |
| Core | Audit (hash-chained, UI viewer) | Later | 1.5 | Partial: JSON-lines file (`services/audit_log.py`) |
| Core | LLM gateway (routing, fallback, cost) | Later | 1.5 | Partial: provider switch only (`core/llm.py`) |
| Core | Memory (short, episodic, semantic) | MVP short+semantic; episodic Later | 1 / 1.5 | Partial: optional checkpointer (`agents/graph.py:47`), KB |
| Core | MCP tool servers | MVP: kubernetes, observability, servicenow (incidents only); Later: knowledge (move), servicenow CMDB/changes, ansible, powershell (required by the Phase 2 gate) | 1 / 1.5 | Partial: read-only `mcp_server.py` |
| Core | Evals (local runner MVP; CI gate Later) | MVP / Later | 1 / 1.5 | Partial: scripts exist, gate not effective (V2_ROADMAP F6) |
| Core | Event bus (Redis Streams) + DLQ | MVP | 1 | Missing (DB-polling worker today, `api/main.py:192`) |
| Ops | Employee ticket flow | MVP | — | Exists |
| Ops | Alertmanager webhook → incident | MVP | 1 | Missing |
| Ops | ServiceNow incidents (MVP); CMDB and change records (Later) | MVP / Later | 1 / 1.5 | Missing (mocks only, `services/enterprise_api.py`) |
| Ops | Runbook RAG + context builder | MVP | 1 | Partial (policy RAG) |
| Ops | Observe → reason → act → validate → rollback graph | MVP | 1 | Missing |
| Ops | Sandbox app + 5 chaos scenarios | MVP | 1 | Missing |
| Ops | Grafana dashboard (time to resolve, tokens, cost) | Later | 2 | Missing |
| Vendor | Vendor + document upload with provenance | MVP | 3 | Missing (KB upload exists, `api/admin.py:405`) |
| Vendor | Typed extraction with page citations | MVP | 3 | Missing |
| Vendor | Neo4j vendor graph, concentration risk | MVP | 3 | Missing |
| Vendor | 3 specialist agents + claim verifier | MVP | 3 | Missing |
| Vendor | Reviewer accept/override, PDF export | MVP | 3 | Missing |
| Vendor | Expiry monitoring + copilot chat | Later | 3–4 | Missing |

## 5. Non-goals

- Azure, multi-cloud or hybrid-cloud deployment (V2_DESIGN.md §7 "honest limits").
- Acting on real customer IAM/HR systems. Ops actions run only against the sandbox namespace and a ServiceNow developer instance.
- Auto-executing any high-risk step. High-risk always needs a human approver.
- Replacing a full ITSM product; ServiceNow remains the system of record.
- Legal advice in vendor reports; findings are evidence-cited risk signals for a human reviewer.
- Mobile apps; the web app is responsive only.

## 6. Success metrics

Targets are goals, not measurements. Measured values live only in PROGRESS.md's metrics snapshot.

| Metric | Target | How measured | Phase |
|---|---|---|---|
| Unit/integration tests green | 100% pass on `main` | `pytest tests/ -q` in CI; count published by CI badge (planned) | 0 |
| Doc numbers traceable | 100% have command + date + model + commit | Manual check of PROGRESS.md metrics table | 0 |
| Triage accuracy | ≥ previous historical value on 27-ticket val set | `python -m dspy_modules.triage --eval-only` (planned, G5) | 0 |
| RAG faithfulness | ≥ 0.8 (existing gate) | `python tests/eval_rag.py` | 0 |
| KB answer-or-escalate | 0 wrong answers; ≥ 80% answerable answered | `python tests/eval_kb_coverage.py` (existing exit criteria, `tests/eval_kb_coverage.py:103`) | 0 |
| Resolved-ticket latency P50 | < 2 s (CLAUDE.md target) | `python tests/load_test.py` against throwaway SQLite (after G4) | 0–1 |
| Chaos scenarios resolved end to end | 5/5 locally | `evals/` ops golden set (planned) | 1 gate |
| High-risk steps executed without approval | 0 | Audit chain query + policy unit tests (planned) | 1 |
| Audit chain integrity | Verifies with no break | `python -m core.audit verify` (planned) | 1 |
| Deploy rolled back on purpose | ≥ 1 | Helm history + INCIDENTS.md (planned) | 2 gate |
| Cost per resolved incident | Tracked, trend down | `llm_calls` table / Grafana (planned) | 2 |
| Vendor document sets assessed | 10 | `reviews` table count (planned) | 3 gate |
| Reviewer override rate | Tracked | `reviews` with `decision='override'` / total (planned) | 3 |
| Findings without a citation | 0 | Claim-verifier eval (planned) | 3 |
