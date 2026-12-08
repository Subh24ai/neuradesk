# NeuraDesk — API Reference (existing + planned)

> 2026-12-08, commit `1bcb516`. Existing endpoints are read from the route decorators; the "Source" column
> is the decorator line. FastAPI's OpenAPI docs (`/docs`) are generated in development and switched
> off in production (`api/main.py:256`). Rate limits apply only when `APP_ENV=production`
> (`core/ratelimit.py`). **(planned)** endpoints are proposals that get fixed when their task lands.

Auth legend:
- **public**: no credentials.
- **JWT**: `Authorization: Bearer <access token>` checked by `get_current_user` (`api/auth.py:305`), which includes the blocklist and active checks.
- **bearer-session**: raw bearer read by `_active_payload` (`api/auth.py:223`).
- **stream token**: 60-second, stream-scoped JWT (`api/auth.py:127-130`).
- **A2A key**: `A2A_API_KEY`, constant-time compare; returns 503 if unset (`api/a2a.py:50`).
- **enterprise secret**: `ENTERPRISE_API_SECRET` bearer on the mock service.

Role legend: *any* = any authenticated user; `admin` = enforced by `_require_admin` (`api/admin.py:81`, `api/org.py:25`).

## 1. Main API (port 8000, `api/main.py`)

### Meta

| Method | Path | Auth | Role | Limit | Source |
|---|---|---|---|---|---|
| GET | `/health` | public | — | — | `api/main.py:343` |
| GET | `/health/deep` | public | — | — | `api/main.py:349` |
| GET, HEAD | `/{full_path:path}` (SPA fallback) | public | — | — | `api/main.py:1088` |

### Tickets

| Method | Path | Auth | Role | Limit | Source |
|---|---|---|---|---|---|
| GET | `/tickets/` | JWT | any (own tickets) | — | `api/main.py:441` |
| GET | `/tickets/summary` | JWT | any (own) | — | `api/main.py:491` |
| POST | `/tickets` | JWT | any | 30/min | `api/main.py:511` |
| GET | `/tickets/{ticket_id}` | JWT | owner (404 otherwise) | — | `api/main.py:562` |
| POST | `/tickets/{ticket_id}/confirm-action` | JWT | owner | — | `api/main.py:596` |
| POST | `/tickets/{ticket_id}/cancel` | JWT | owner | — | `api/main.py:640` |
| GET | `/tickets/{ticket_id}/comments` | JWT | owner (admin comments on own ticket) | — | `api/main.py:679` |
| WS | `/ws/{ticket_id}` | JWT sent as first message `{"token": ...}` | owner | — | `api/main.py:974` |

### Auth (`/auth`, `api/auth.py`)

| Method | Path | Auth | Role | Limit | Source |
|---|---|---|---|---|---|
| GET | `/auth/config` | public | — | — | `api/auth.py:344` |
| GET | `/auth/me` | JWT | any | — | `api/auth.py:356` |
| PATCH | `/auth/me` | JWT | any | — | `api/auth.py:960` |
| POST | `/auth/register` | public (`ORG_CREATION_SECRET` needed to create an org if set, `api/auth.py:341`) | — | 10/min | `api/auth.py:369` |
| POST | `/auth/verify-otp` | public | — | 10/min | `api/auth.py:517` |
| POST | `/auth/resend-otp` | public | — | 3/min | `api/auth.py:589` |
| POST | `/auth/forgot-password` | public | — | 5/min | `api/auth.py:630` |
| POST | `/auth/reset-password` | public (OTP in body) | — | — | `api/auth.py:657` |
| POST | `/auth/login` | public | — | 20/min | `api/auth.py:981` |
| POST | `/auth/refresh` | bearer-session | any | — | `api/auth.py:714` |
| POST | `/auth/change-password` | bearer-session | any | — | `api/auth.py:763` |
| POST | `/auth/logout` | bearer-session | any | — | `api/auth.py:821` |
| GET | `/auth/sessions` | bearer-session | any (own) | — | `api/auth.py:842` |
| DELETE | `/auth/sessions/{jti}` | bearer-session | any (own) | — | `api/auth.py:898` |
| DELETE | `/auth/sessions` (all other sessions) | bearer-session | any (own) | — | `api/auth.py:941` |

### Organisation (`/orgs`, `api/org.py`)

| Method | Path | Auth | Role | Source |
|---|---|---|---|---|
| GET | `/orgs/me` | JWT | any | `api/org.py:34` |
| POST | `/orgs/invite/regenerate` | JWT | admin | `api/org.py:60` |
| GET | `/orgs/members` | JWT | admin | `api/org.py:94` |
| PATCH | `/orgs/members/{user_id}` (role `admin`/`member`, active) | JWT | admin | `api/org.py:128` |

### Admin (`/admin`, `api/admin.py`, all org-scoped)

| Method | Path | Auth | Role | Source |
|---|---|---|---|---|
| GET | `/admin/tickets` | JWT | admin | `api/admin.py:114` |
| GET | `/admin/stats` | JWT | admin | `api/admin.py:165` |
| PATCH | `/admin/tickets/{ticket_id}` (resolve / note) | JWT | admin | `api/admin.py:205` |
| POST | `/admin/tickets/{ticket_id}/comments` | JWT | admin | `api/admin.py:245` |
| GET | `/admin/tickets/{ticket_id}/comments` | JWT | admin | `api/admin.py:286` |
| POST | `/admin/kb` (text) | JWT | admin | `api/admin.py:324` |
| POST | `/admin/kb/upload` (PDF/DOCX/MD/TXT, 10 MB) | JWT | admin | `api/admin.py:405` |
| GET | `/admin/kb` | JWT | admin | `api/admin.py:463` |
| DELETE | `/admin/kb/{doc_id}` | JWT | admin | `api/admin.py:487` |
| POST | `/admin/invites` | JWT | admin | `api/admin.py:513` |
| GET | `/admin/invites` | JWT | admin | `api/admin.py:547` |
| DELETE | `/admin/invites/{invite_id}` | JWT | admin | `api/admin.py:578` |
| POST | `/admin/stream-token` | JWT | admin | `api/admin.py:650` |
| GET | `/admin/stream?token=` (SSE) | stream token | admin | `api/admin.py:670` |

### A2A (`api/a2a.py`)

| Method | Path | Auth | Source |
|---|---|---|---|
| GET | `/.well-known/agent.json` | public | `api/a2a.py:188` |
| POST | `/tasks/send` | A2A key | `api/a2a.py:198` |
| POST | `/tasks/sendSubscribe` (SSE, max concurrent from config) | A2A key | `api/a2a.py:277` |

## 2. Mock enterprise API (port 8001, `services/`)

All endpoints use the enterprise secret and write to the audit log (`services/audit_log.py:106`).
In v2 these remain **test/offline doubles** (ADR-0007).

| Method | Path | Destructive | Source |
|---|---|---|---|
| POST | `/itsm/reset-password` | yes | `services/enterprise_api.py:127` |
| POST | `/itsm/provision-access` | yes | `services/enterprise_api.py:167` |
| POST | `/hr/approve-leave` | no | `services/enterprise_api.py:207` |
| POST | `/itsm/create-incident` | no | `services/enterprise_api.py:249` |
| POST | `/itsm/notify-manager` | no | `services/enterprise_api.py:291` |
| POST | `/iam/revoke-access` | yes | `services/iam_api.py:103` |
| POST | `/iam/lock-account` | yes | `services/iam_api.py:137` |
| POST | `/iam/delete-account` (body `confirm=true`) | yes | `services/iam_api.py:170` |

## 3. MCP (stdio, `mcp_server.py`)

`search_knowledge`, `get_ticket_status`, `resolve_ticket_info`, `list_ticket_categories`: read-only,
with no auth because it runs as a local stdio process (`mcp_server.py:95-184`). Planned: moves to `mcp_servers/knowledge/`.
New planned servers: `servicenow`, `kubernetes`, `ansible`, `powershell`, `observability`. Each exposes
tools that carry `read_only`, `timeout_s` and `rollback_tool` metadata (ARCHITECTURE.md §4 `ToolSpec`). The
executor enforces each agent's allow-list.

## 4. Planned endpoints

Roles use the five-role model (USER_WORKFLOWS.md §1). "viewer+" means viewer, operator, approver or admin.
Every write is audited (ADR-0009). Org scoping is applied to all of them.

### Core

| Method | Path | Auth | Role | Purpose | Phase |
|---|---|---|---|---|---|
| GET | `/approvals?status=pending` | JWT | operator+ (view), approver | Approval queue | 1 |
| GET | `/approvals/{id}` | JWT | operator+ | Approval card data | 1 |
| POST | `/approvals/{id}/decision` | JWT | approver, admin | `{decision: approved|edited|rejected, edited_args?, reason?}` → `nd:events:approvals` | 1 |
| GET | `/audit?subject=&actor=&from=&to=` | JWT | admin | Audit chain entries (own org) | 1 |
| GET | `/audit/verify` | JWT | admin | Chain verification status | 1 |
| GET | `/runs/{run_id}` | JWT | viewer+ | Generic run state + trace links | 1 |
| GET | `/llm/usage?from=&to=&group_by=` | JWT | operator+, admin | Tokens and cost from `llm_calls` | 1 |
| GET | `/evals/runs` | JWT | operator+, admin | Eval run history | 1 |
| GET | `/dlq` | JWT | admin | Dead-lettered events | 1 |
| POST | `/dlq/{event_id}/retry` / `discard` | JWT | admin | DLQ actions | 1 |
| PATCH | `/orgs/members/{user_id}` | JWT | admin | **Changed:** role pattern extended to 5 roles (today `api/models.py:430`) | 1 |
| PUT | `/admin/integrations/{kind}` | JWT | admin | ServiceNow/Slack/SMTP credentials, encrypted at rest (P0-S1 pattern); write-only, never returned | 1–2 |

### Ops pack

| Method | Path | Auth | Role | Purpose | Phase |
|---|---|---|---|---|---|
| POST | `/alerts/webhook` | shared secret header (HMAC planned) | — | Alertmanager receiver → `nd:events:alerts`, 202 | 1 |
| GET | `/incidents` | JWT | viewer+ | List incidents | 1 |
| POST | `/incidents` | JWT | operator+ | Manual incident | 1 |
| GET | `/incidents/{id}` | JWT | viewer+ | Detail: CI, context, plans, steps, validation | 1 |
| GET | `/incidents/{id}/stream` | JWT (WS first message) or stream token (SSE) | viewer+ | Live timeline | 1 |
| POST | `/incidents/{id}/plans/{plan_id}/steps/{step_id}/edit` | JWT | operator+ | Edit args before approval (creates new plan version) | 1 |
| POST | `/sandbox/chaos/{scenario}` | anonymous session cookie + rate limit | public | Trigger chaos in sandbox namespace only | 1 (local), 2 (public) |
| GET | `/sandbox/status` | public | — | Sandbox health + current incident | 1 |

The employee-ticket endpoints in §1 stay as they are. `POST /tickets` additionally publishes
`ticket.created` (planned).

### Vendor-risk pack (Phase 3)

| Method | Path | Auth | Role | Purpose |
|---|---|---|---|---|
| GET / POST | `/vendors` | JWT | viewer+ / operator+ | List / create |
| GET / PATCH / DELETE | `/vendors/{id}` | JWT | viewer+ / operator+ / admin | Detail / update / delete (cascades retention) |
| POST | `/vendors/{id}/documents` | JWT | operator+ | Upload (type/size limits, retention date) |
| GET | `/vendors/{id}/documents` | JWT | viewer+ | List with versions |
| GET | `/vendors/{id}/facts` | JWT | viewer+ | Extracted schema with citations |
| POST | `/vendors/{id}/assessments` | JWT | operator+ | Start / re-run assessment |
| GET | `/vendors/{id}/assessments/{run_id}` | JWT | viewer+ | Findings + draft report |
| POST | `/vendors/{id}/reviews` | JWT | approver, admin | Accept / override (reason) / re-assess |
| GET | `/vendors/{id}/report.pdf` | JWT | viewer+ | Export approved report |
| POST | `/vendors/{id}/copilot` | JWT | operator+ | Grounded Q&A |
| GET | `/vendors/graph/concentration` | JWT | viewer+ | Shared-subprocessor risk |
