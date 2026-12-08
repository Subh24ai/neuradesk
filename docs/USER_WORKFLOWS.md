# NeuraDesk v2 — User Workflows and Screens

> 2026-12-08, Phase 0-A. Personas are defined in [PRD.md](PRD.md) §2. **(planned)** = not built.
> Existing screens cite `frontend/src/...`. Roles: `member`, `viewer`, `operator`, `approver`, `admin`.
> Only `admin` and `member` exist today (`api/models.py:94`, `api/models.py:430`).

## 1. Roles

| Role | Who | Can do | Exists |
|---|---|---|---|
| `member` | IT employee (P1) | Submit tickets, confirm/cancel own destructive actions, see own tickets | Yes |
| `viewer` | Read-only stakeholder; public demo visitor in the sandbox org (P5) | See incidents, plans, outcomes, dashboards; no actions | Planned |
| `operator` | Ops engineer (P2) | Everything viewer can + open manual incidents, edit plans, run low-risk steps | Planned |
| `approver` | Senior ops engineer (P2) / vendor reviewer (P3) | Everything operator can + approve/reject high-risk steps; accept/override vendor reports | Planned |
| `admin` | Org admin (P4) | Members, roles, invites, KB, integrations, audit; implies approver | Yes (today: everything admin-only in `api/admin.py`, `api/org.py`) |

Today, role checks are `_require_admin` (`api/admin.py:81`, `api/org.py:25`) and a client-side nav filter
(`frontend/src/App.tsx:336`). v2 adds a core `require_role(*roles)` dependency (planned). Server
checks stay authoritative.

## 2. Step-by-step workflows

### P1 IT employee — submit a ticket (exists)

```mermaid
flowchart TD
  A[Open app] --> B{Signed in?}
  B -- no --> C[LoginForm: credentials → OTP<br/>frontend/src/components/LoginForm.tsx:13]
  C --> D
  B -- yes --> D[Home: TicketForm + RecentTickets<br/>TicketForm.tsx:44, HomePanels.tsx:40]
  D --> E[Type request / attach screenshot → Submit]
  E --> F[AgentTimeline streams nodes<br/>AgentTimeline.tsx:139]
  F --> G{Outcome}
  G -- resolved --> H[Read answer]
  G -- awaiting_confirmation --> I[Confirm or Cancel]
  I --> F
  G -- escalated --> J[Plain-language reason; support follows up]
  H & J --> K[History: TicketHistory.tsx:262]
```

1. Sign in. The first login verifies the OTP; in dev without SMTP, the OTP is revealed inline.
2. Submit text and/or a screenshot. A request with several asks is split into separate tickets.
3. Watch the timeline: triage → knowledge → action → (escalation).
4. If a destructive action is detected, confirm or cancel (`POST /tickets/{id}/confirm-action` / `cancel`).
5. Read the result; later, find it in ticket history.

### P2 Ops engineer / approver — incident with approval (planned)

1. Get a notification (Slack/email, existing channels) with a link to the incident.
2. Open **Incident detail**: alert, affected CI from CMDB, metrics/log excerpts, runbook citations, similar past incidents.
3. Read **Plan**: ordered steps, each with risk badge (auto / low / high), expected effect, rollback.
4. On the **Approval card** for each high-risk step: Approve, Edit args (diff shown), or Reject (reason required).
   The ServiceNow change-record number is shown.
5. Watch execution and **Validation** (metric before/after). If validation fails, see the automatic rollback and the escalation.
6. Close: summary, audit entries and the LangSmith/Grafana links.

```mermaid
stateDiagram-v2
  [*] --> open
  open --> diagnosing
  diagnosing --> awaiting_approval: any high-risk step
  diagnosing --> executing: all auto/low
  awaiting_approval --> executing: approved / edited
  awaiting_approval --> escalated: rejected
  executing --> validating
  validating --> resolved: metrics recovered
  validating --> rolled_back: not recovered
  rolled_back --> escalated
  resolved --> [*]
  escalated --> [*]
```

### P3 Vendor-risk reviewer (planned)

1. **Vendors list** → New vendor (name, website, owner).
2. **Vendor detail** → Upload documents (PDF/DOCX, size and type limits; retention notice shown).
3. Wait for ingestion; see the **Extracted facts** table, where every field links to page and chunk.
4. Open the **Assessment report**: risk tier, findings grouped by security / privacy / contract, each with citations; unverified claims are not shown.
5. Decide: Accept, Override (reason required; feeds the eval set) or Re-assess.
6. Export PDF. Set the review-due date; expiry reminders arrive by notification.
7. Optional: ask the **Copilot** questions grounded on this vendor's documents and graph.

### P4 Org admin (mostly exists)

1. Sign up with an org name and become admin (`api/auth.py:369`).
2. Admin → **Needs review** tab: escalated and awaiting tickets (`AdminDashboard.tsx:1260`, tab `review`).
3. Resolve or comment on a ticket (`PATCH /admin/tickets/{id}`, `POST .../comments`).
4. **Knowledge** tab: upload policies (PDF, DOCX, MD, TXT; 10 MB limit `api/admin.py:354`).
5. **People** tab: invite codes, change roles/deactivate (`PATCH /orgs/members/{id}`).
6. Live feed via SSE with a 60 s stream token (`api/admin.py:650`, `:670`).
7. (Planned) **Integrations**: ServiceNow, Slack, SMTP; credentials encrypted at rest and never shown again after saving. **Audit** viewer with chain-verify status. **Cost** dashboard. **DLQ** viewer.

### P5 Public demo visitor (planned)

1. Open the public **Sandbox** page; no sign-up, acting as an anonymous `viewer` in the sandbox org.
2. Pick a chaos scenario (kill pod, fill disk, bad config, memory leak, expired cert). Buttons are rate-limited and one incident runs per visitor at a time.
3. Watch the incident live: alert → diagnosis → plan → policy (high-risk steps are approved by a scripted demo approver, labelled as such) → fix → validation.
4. See time to resolve, tokens and cost for the run, plus links to the trace.

## 3. Screens

| # | Screen | Component today | What it shows | Roles | Status |
|---|---|---|---|---|---|
| S1 | Sign-in / sign-up / OTP / forgot / reset | `LoginForm.tsx:150` (steps at `:13`) | Credentials, org creation, OTP entry, dev OTP reveal | anonymous | Exists |
| S2 | Home: new ticket | `TicketForm.tsx:44`, `HomePanels.tsx:7,40,125` | Ticket form, screenshot attach, needs-action banner, recent tickets, how it works | member+ | Exists |
| S3 | Live timeline | `AgentTimeline.tsx:139` | Per-node progress, result, confirm/cancel buttons | member+ (own ticket) | Exists |
| S4 | Ticket history | `TicketHistory.tsx:262` | Filterable list, detail, retry | member+ (own) | Exists |
| S5 | Admin: Needs review / All tickets | `AdminDashboard.tsx:1264` tabs `review`, `tickets` | Org tickets, status filters, resolve, comments, live feed | admin | Exists |
| S6 | Admin: Knowledge | `AdminDashboard.tsx` tab `kb` | Upload/list/delete policy docs | admin | Exists |
| S7 | Admin: People | `AdminDashboard.tsx` tab `people` | Members, roles, deactivate, invites | admin | Exists |
| S8 | Account settings | `AccountSettings.tsx:394` | Profile, password change, sessions with device, revoke | member+ | Exists |
| S9 | Error fallback | `ErrorBoundary.tsx:12` | Crash recovery | all | Exists |
| S10 | Incidents list | — | Open/closed incidents, status, CI, severity, time to resolve | viewer+ | Planned |
| S11 | Incident detail + plan | — | Alert, CI, context, plan steps with risk and rollback, timeline, validation | viewer+ | Planned |
| S12 | Approval card / queue | — | Pending high-risk steps, diff, change record, approve/edit/reject | approver, admin (view: operator) | Planned |
| S13 | Audit log viewer | — | Chain entries, filters, verify status | admin (own org) | Planned |
| S14 | Cost and quality dashboard | — | Tokens, cost per run, eval results, latency (embeds Grafana) | operator+, admin | Planned |
| S15 | DLQ viewer | — | Dead-lettered events, retry/discard | admin | Planned |
| S16 | Integrations settings | — | ServiceNow, Slack, SMTP (write-only, encrypted at rest), test buttons | admin | Planned |
| S17 | Vendors list | — | Vendors, risk tier, next review | viewer+ (vendor pack) | Planned |
| S18 | Vendor detail / documents / extracted facts | — | Uploads, provenance, extracted schema with citations | operator+ | Planned |
| S19 | Assessment report + review | — | Findings, citations, accept/override/re-assess, PDF export | approver, admin (view: viewer+) | Planned |
| S20 | Vendor copilot | — | Grounded chat on one vendor | operator+ | Planned |
| S21 | Public sandbox | — | Chaos buttons, live incident, metrics | anonymous / viewer | Planned |

### Role × screen matrix (target)

| Screen | member | viewer | operator | approver | admin |
|---|---|---|---|---|---|
| S1–S4, S8 | ✓ | ✓ | ✓ | ✓ | ✓ |
| S5–S7 | — | — | — | — | ✓ |
| S10, S11, S17 | — | ✓ | ✓ | ✓ | ✓ |
| S12 decide | — | — | view | ✓ | ✓ |
| S13, S15, S16 | — | — | — | — | ✓ |
| S14 | — | — | ✓ | ✓ | ✓ |
| S18, S20 | — | — | ✓ | ✓ | ✓ |
| S19 decide | — | view | view | ✓ | ✓ |
| S21 | public | ✓ | ✓ | ✓ | ✓ |

Navigation needs a client router once S10+ exist (ADR-0002); today the app switches between
`'form' | 'history' | 'admin' | 'account'` views (`frontend/src/App.tsx:40`).
