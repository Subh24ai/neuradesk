# NeuraDesk v2: API and event schemas

Dec 15, 2026. Every new or changed endpoint and event for the v2.0 features in [FEATURES.md](FEATURES.md). Tables are in [DATA_MODEL.md](DATA_MODEL.md); flows in [ARCHITECTURE.md](ARCHITECTURE.md).

## 0. What v2.0 ships under option D (Decision 10)

This document specifies the full v2 API. v2.0 ships this subset; the rest follows in v2.1 unchanged.

| Area | In v2.0 | Deferred to v2.1 |
|---|---|---|
| Identity (§2) | `GET /auth/me` with `roles`; `PUT /v2/admin/users/{id}/roles`; `GET /v2/admin/users`; external identity link and unlink (Okta) | API keys, admin session management |
| Tickets (§3) | v1 `POST /tickets`, `GET /tickets…` and the v1 WebSocket stay for the portal. New: `GET /v2/tickets/{id}`, `/confirm`, `/decline`, `/explanation`, `/events` (polling) | `POST /v2/tickets` (C4), messages, attachments, feedback, `WS /v2/ws/tickets/{id}` |
| Analyst (§4) | `GET /v2/dlq`, `POST /v2/dlq/{id}/retry` (R4) | Queue, assign, takeover, plan edit, resume, notes, reply, resolve, escalate |
| Approvals (§4) | List, detail, approve, decline | Edit |
| Incidents (§4) | `GET /v2/tickets/{id}/incident` (feeds the incident panel) | — |
| Admin (§7) | Policy (get, put, versions, simulate), catalogue, autonomy pause and resume, budget, usage, inbound sources | Connectors, tools, agent permissions, SLA, knowledge |
| Audit (§7) | Events, verify, CSV export | Rollback trigger |
| Health, metrics, webhooks (§7) | `/health`, `/health/deep`, `/metrics`; `POST /v2/webhooks/alertmanager/{source_id}` | Grafana webhook |
| Demo (§7) | `POST /v2/demo/sessions` leases a **seat** in the shared demo org. Response: `{seat_id, expires_at, accounts, queue_position?, estimated_wait_s?}`. Also `GET /v2/demo/scenarios` and `POST /v2/demo/chaos/{kill_pod|bad_deploy}` | Per-visitor orgs and the other three chaos scenarios |
| Events (§6) | Intake event (portal and alert sources), run commands, run events, audit export, tool-call contract | Ingest commands |
| v1 removal (§9) | Not in v2.0: the v1 routes stay because U1 and U2 moved. Only `/admin/tickets/{id}/approve` and `/reject` are replaced by `/v2/approvals` (B9) | All other removals |

## 1. Conventions

- **Prefix:** all new and changed endpoints live under `/v2`. The existing unversioned routes stay until the frontend has moved (M20–M22), then are removed in M24 (§9). The public API [C4] is `/v2` only.
- **Auth:**
  - `JWT`: the existing session token.
  - `Key`: an API key, sent as `Authorization: Bearer nd_<prefix>_<secret>` [R6].
  - `Source`: webhook auth [C8].
  - Every row below names the role (R1–R4) or key scope required. Requests from another org's resource return `404`, never `403`, so IDs can't be probed.
- **Identity** always comes from the token or key (Principle 3). No request body accepts `user_id`, `requester` or `org_id` for the caller.
- **Writes:** every `POST` that creates something accepts an `Idempotency-Key` header. Repeating a key returns the first result [C4, T14]. Built for `POST /tickets`: the same key and body returns the first ticket with `Idempotent-Replay: true`, at any later time; the same key with another body → `422 IDEMPOTENCY_KEY_REUSED`. Keys are per user.
- **Errors:** `{"error": str, "code": str, "details": object | null, "trace_id": str}`. Codes are listed in §8.
- **Rate limits [P10]:** per IP (`RATE_LIMIT_PER_IP`, 600/minute), per org (`RATE_LIMIT_PER_ORG`, 3000/minute) and, with API keys in v2.1, per key. `429` with `Retry-After`. `POST /tickets` also allows 30/minute per IP and 120/minute per org; `/auth` keeps its own stricter limits. Counters are in Redis; while it is down each process counts in memory.
- **Pagination:** `?limit=` (max 100) and `?cursor=`. Responses carry `next_cursor`.
- **Long work:** never done in the request. Endpoints that start or resume work return `202 Accepted` with the current status [P1, P2].

## 2. Identity, roles and keys [R1–R4, R6, U9]

| Method and path | Auth | Purpose | Notes |
|---|---|---|---|
| `GET /auth/me` (changed) | JWT | Profile | Adds `roles: string[]` (per org) and `permissions: string[]` |
| `GET /v2/admin/users` | R4 | List members with roles and status | Filters: `role`, `q` |
| `PUT /v2/admin/users/{id}/roles` | R4 | Replace a member's roles | Body `{roles: ["requester","agent","approver","admin"]}`. Can't remove the last admin. Audited `role.granted` / `role.revoked` |
| `GET /v2/admin/api-keys` | R4 | List keys | Prefix, scopes, last used; never the secret |
| `POST /v2/admin/api-keys` | R4 | Create a key | Body `{name, scopes, expires_at?}`. The response shows `key` **once** |
| `DELETE /v2/admin/api-keys/{id}` | R4 | Revoke | Audited |
| `GET /v2/admin/users/{id}/sessions`, `DELETE /v2/admin/users/{id}/sessions` | R4 | See and end a member's sessions [U9] | Uses the existing `user_sessions` |
| `PUT /v2/admin/users/{id}/identities/{connector_id}` | R4 | Link an external (Okta) account | Body `{external_id}`. The server checks the account exists through `okta.user.get` [Principle 3] |
| `DELETE /v2/admin/users/{id}/identities/{connector_id}` | R4 | Unlink | Audited |

## 3. Tickets: requester and public API [C1, C4, C10, C12, A7, L9, S15, U1, U2]

| Method and path | Auth | Purpose |
|---|---|---|
| `POST /v2/tickets` | JWT (R1) or Key `tickets:write` | Create a ticket → `202` |
| `GET /v2/tickets` | JWT (R1: own; R2 and R4: org) or Key `tickets:read` | List |
| `GET /v2/tickets/{id}` | Same | Detail |
| `GET /v2/tickets/{id}/messages` | Same | Conversation (internal notes only for R2 and R4) |
| `POST /v2/tickets/{id}/messages` | JWT (requester) or Key | Answer a clarifying question or add information [C1, A7] → `202` |
| `POST /v2/tickets/{id}/attachments` | JWT (requester, R2) | Multipart upload, ≤ 10 MB, PNG, JPEG or PDF [C10] → `201 {attachment_id, scan_status}` |
| `GET /v2/attachments/{id}` | Ticket readers | `302` to a 5-minute signed URL |
| `POST /v2/tickets/{id}/confirm` | JWT, requester only | Confirm own low-risk action. Body `{approval_id, plan_hash}` → `202` |
| `POST /v2/tickets/{id}/decline` | JWT, requester only | Decline the proposed action. Body `{approval_id, reason?}` → `202` |
| `POST /v2/tickets/{id}/cancel` | JWT (requester) | Cancel a queued or waiting ticket |
| `GET /v2/tickets/{id}/events?after_seq=n` | Ticket readers | Timeline replay [U2] |
| `GET /v2/tickets/{id}/explanation` | Requester, R2, R4 | Sources, policy rules and plan [S15] |
| `POST /v2/tickets/{id}/feedback` | JWT (requester) | Body `{message_id, rating: 1|-1, reason?, comment?}` [L9] |

**`POST /v2/tickets` body:**

```json
{ "text": "I can't sign in to Okta, my account is locked",
  "kind_hint": null,
  "attachment_ids": [],
  "impact": null, "urgency": null }
```

- `kind_hint` is `question`, `request` or `incident`. It is advisory: the supervisor decides.
- `impact` and `urgency` (1–3) may be set by R2 and API keys. For R1 they are inferred [C12].

**`202` response:** `{ "ticket_id": "…", "status": "queued", "events_url": "/v2/tickets/…/events", "ws_url": "/v2/ws/tickets/…" }`

**`GET /v2/tickets/{id}`** (shape shared by R1 and R2; fields marked † are R2 and R4 only):

```json
{
  "id": "…", "kind": "request", "source": "portal", "status": "awaiting_confirmation",
  "category": "account.unlock", "priority": "P3",
  "sla": {"ack_due_at": "…", "resolve_due_at": "…", "breached": false},
  "requester": {"id": "…", "display": "Asha R."},
  "assignee": {"user_id": null, "group": "service-desk"},
  "pending": {
    "type": "confirmation",
    "approval_id": "…", "plan_id": "…", "plan_version": 1, "plan_hash": "hex…",
    "summary": "Unlock your Okta account (asha@example.test)",
    "steps": [{"seq": 1, "tool": "okta.user.unlock", "target": {"display": "You"},
               "expected_effect": "Account unlocked", "rollback": "None needed",
               "risk_class": "low", "policy": {"decision": "confirm", "rules": ["P-LOW-SELF"],
               "reason": "Changes your own account"}}],
    "expires_at": "…"
  },
  "question": null,
  "resolution": null,
  "external": {"system": "servicenow", "id": "INC0010042"},
  "run": {"id": "…", "status": "waiting_confirmation"},
  "trace_id": "…",                   "†": "trace_id, run, internal fields are R2/R4 only",
  "created_at": "…", "updated_at": "…"
}
```

- `question` is set while the status is `waiting_requester`: `{message_id, text, expected: "free_text"|"choice", choices?}` [A7].
- `confirm` checks, in one transaction: the caller is the requester; the approval is `pending`, of kind `confirmation`, and not expired; and `plan_hash` matches. A mismatch returns `409 PLAN_CHANGED` and the client re-reads the ticket.
- **Changed from v1:** `POST /tickets/{id}/confirm-action` is replaced by `/v2/tickets/{id}/confirm`, which carries `approval_id` and `plan_hash` (RC-23).

## 4. Analyst, approvals and incidents [R2, R3, A11, S4, U3, U4, U5]

**Analyst (R2):**

| Method and path | Purpose | Notes |
|---|---|---|
| `GET /v2/queue` | Analyst queue [U3] | Filters `status`, `priority`, `kind`, `assignee=me|none|any`, `sla=breached|due_1h`, `q`. Sort `sla_resolve_due_at` |
| `POST /v2/tickets/{id}/assign` | Take or assign | Body `{user_id | null, group?}` |
| `POST /v2/tickets/{id}/takeover` | Pause the AI [A11] | Run → `paused_by_analyst`. The worker stops before its next node; a step already calling a tool finishes |
| `PUT /v2/tickets/{id}/plan` | Edit the plan [A11] | Body `{based_on_version, steps:[{tool, args, target_ref, expected_effect}], rationale}`. Creates version n+1 (`author_type = user`), re-validates schemas and re-runs policy. Returns the new plan with decisions; `409` if `based_on_version` isn't current |
| `POST /v2/tickets/{id}/resume` | Hand back to the AI [A11] | Body `{use_plan_version?}` → `202` |
| `POST /v2/tickets/{id}/notes` | Internal note | Body `{body}` |
| `POST /v2/tickets/{id}/reply` | Public reply to the requester | Body `{body}` |
| `POST /v2/tickets/{id}/resolve` | Resolve manually | Body `{resolution}`. Ends the run as `handed_off`; audited |
| `POST /v2/tickets/{id}/escalate` | Move to another group | Body `{group, reason}` |
| `GET /v2/dlq`, `POST /v2/dlq/{id}/retry` | Inspect and retry dead-lettered work [P2] | R4 for retry |

**Approvals (R3; the named approver or the approver group):**

| Method and path | Purpose | Notes |
|---|---|---|
| `GET /v2/approvals` | Inbox [U4] | `?status=pending|decided&mine=true`. Only approvals the caller may decide, plus their history |
| `GET /v2/approvals/{id}` | Approval card | Plan, steps, risk, policy rules and reasons, target, preview (if any, RC-14), rollback, requester, expiry, related KB citations |
| `POST /v2/approvals/{id}/approve` | Approve | Body `{plan_hash, comment?}` → `202`. Checks: role and scope; not the requester or plan author (`403 SEPARATION_OF_DUTIES`); `pending` and not expired (`409 APPROVAL_CLOSED`); hash matches (`409 PLAN_CHANGED`) |
| `POST /v2/approvals/{id}/decline` | Decline | Body `{reason}` (required) |
| `POST /v2/approvals/{id}/edit` | Edit, then re-decide | Body like `PUT /plan`. Supersedes this approval. A new approval is created when policy still requires one, and the editor can't approve it |

**Changed from v1:** `POST /admin/tickets/{id}/approve` and `/reject` are replaced by `/v2/approvals/{id}/approve` and `/decline`.

**Incidents (R2, R4):**

| Method and path | Purpose |
|---|---|
| `GET /v2/tickets/{id}/incident` | Incident view [U5]: `{alert: {labels, annotations, starts_at, status}, ci: {sys_id, name, class}, evidence: [{type: metric|log|event, query, window, summary, snippet}], diagnosis: {summary, confidence, runbook: {document_id, version}}, plan, validation: {checks:[…], result}}` |

## 5. Live channels [U2, existing admin SSE]

| Channel | Auth | Notes |
|---|---|---|
| `WS /v2/ws/tickets/{id}` | First client message `{"type":"auth","token":"…","after_seq": n}` (token never in the URL, Phase 0 #10) | The server replays `run_events` with `seq > n`, then streams new ones. A client that reconnects sends its last `seq`. The server closes with `4401` on bad auth and `4404` on unknown or foreign tickets. Status shown in the UI must come from `ticket.status` events or `GET /v2/tickets/{id}`, never inferred (Phase 0 #10) |
| `GET /v2/tickets/{id}/events` | As above | Same events over HTTP, for polling fallback |
| `GET /admin/stream` (existing SSE) | Stream token | Adds event types `approval.requested`, `approval.decided`, `ticket.sla_breached`, `killswitch.changed`, `connector.health_changed`, `budget.threshold` |

## 6. Event schemas

### 6.1 Normalised intake event [C8]

Every channel produces this before anything else. It is stored in `inbound_events.payload` and published on `nd:intake`.

```json
{
  "schema": "neuradesk.intake/1",
  "event_id": "uuid",
  "org_id": "uuid",
  "received_at": "2026-12-15T10:00:00.000000Z",
  "source": {"type": "portal|api|alert|a2a", "id": "inbound_source or api_key id or null"},
  "external_id": "dedup key (see DATA_MODEL §3.2)",
  "requester": {"type": "user|integration", "id": "user id or api key id"},
  "kind_hint": "question|request|incident|null",
  "text": "redacted text",
  "attachments": ["attachment id"],
  "alert": {
    "status": "firing|resolved", "fingerprint": "…", "group_key": "…",
    "labels": {"alertname": "PodCrashLooping", "namespace": "sandbox", "service": "shop-api", "severity": "critical"},
    "annotations": {"summary": "…", "runbook_url": "…"},
    "starts_at": "…", "ends_at": "…|null", "generator_url": "…"
  },
  "ticket_id": "uuid (set after create or attach)",
  "traceparent": "00-…"
}
```

- `requester.id` is set by the API from the token, key or source. Text is never parsed for identity.
- `alert` is present only when `source.type = alert`. An alert with `status = resolved` doesn't open a ticket: it is attached to the open one and recorded as validation evidence [A8].

### 6.2 Queue messages [P2]

```json
{"schema": "neuradesk.run/1", "command": "start|resume|cancel",
 "run_id": "uuid|null", "ticket_id": "uuid", "org_id": "uuid",
 "reason": "new_ticket|requester_answered|confirmed|approved|declined|analyst_resume|lease_expired|expired|dlq_retry",
 "ref": {"approval_id": "…", "message_id": "…"}, "traceparent": "…", "attempt": 1}
```

```json
{"schema": "neuradesk.ingest/1", "document_id": "uuid", "org_id": "uuid",
 "action": "ingest|reembed|rescan", "traceparent": "…"}
```

**DLQ entries (`nd:dlq`):** `{original_stream, original_id, key, payload, org_id, ticket_id, error_code, error, deliveries, failed_at}`. `key` is the original message's idempotency key; `error_code` is `too_many_deliveries` or `malformed_message`. Secrets are never in payloads.

**DLQ endpoints** (org admins only):

| Method and path | Response |
|---|---|
| `GET /v2/dlq?limit=` | `{items: [{id, ticket_id, original_stream, error_code, error, deliveries, failed_at}]}`, newest first, the caller's org only. The payload isn't shown. There is no cursor: only the newest 1,000 entries on the server are searched |
| `POST /v2/dlq/{id}/retry` | `202 {ticket_id, status: "pending"}`. The ticket and the message keep their idempotency keys, so finished work isn't repeated. Audited as `queue.message_retried`. `404` for an unknown entry or another org's; `409 ALREADY_HANDLED` if the ticket is no longer `failed` |

Both return `503 QUEUE_UNAVAILABLE` while Redis is down.

### 6.3 Run events: timeline [U2, S15]

Each is a `run_events` row and a WebSocket frame. Envelope: `{"seq": n, "ticket_id", "run_id", "agent", "type", "at", "data": {…}}`. Each type below lists what goes in `data`:

| `type` | `data` | Shown to R1 |
|---|---|---|
| `ticket.status` | `{status, previous}` | Yes |
| `step.started` / `step.finished` | `{node: observe|reason|plan|policy|act|validate|report|clarify|rollback|handoff, duration_ms}` | Yes (as progress) |
| `thinking.summary` | `{text}`: a one- or two-sentence summary, never raw chain-of-thought | Yes |
| `clarification.requested` | `{message_id, text, choices?}` | Yes |
| `plan.proposed` | `{plan_id, version, hash, steps: [{seq, tool, target.display, expected_effect, risk_class}]}` | Yes (target displays only) |
| `policy.decided` | `{plan_step_id, decision, rules, reason}` | Yes |
| `approval.requested` | `{approval_id, kind, expires_at, approver_display}` | Yes |
| `approval.decided` | `{approval_id, status, by_display, reason?}` | Yes |
| `tool.called` | `{tool, purpose, target.display, attempt}` | Yes (no args) |
| `tool.result` | `{tool, purpose, status, summary, latency_ms}` | Yes (summary only) |
| `validation.result` | `{passed, checks: [{name, expected, observed}]}` | Yes |
| `rollback.ran` | `{step_seq, status}` | Yes |
| `run.paused` / `run.resumed` | `{by: analyst|system, reason}` | Yes |
| `run.limit_reached` | `{limit: tool_calls|tokens|cost|wall_time|budget}` | Yes ("passed to a person") |
| `handoff` | `{group, reason}` | Yes |
| `answer` | `{message_id, text, citations: [{document_id, version, title}]}` | Yes |
| `error` | `{code, message}` | Generic message only |

### 6.4 Audit event (export and API shape) [S10]

`{seq, chain_id, occurred_at, actor_type, actor_id, action, object_type, object_id, ticket_id, run_id, plan_id, approval_id, policy_decision_id, reason, data, trace_id, prev_hash, row_hash}`, with hashes as hex. CSV export has the same columns, with `data` as a JSON string.

### 6.5 Tool call (executor ↔ MCP server)

- **MCP `tools/call`** carries `arguments` exactly as validated.
- **HTTP headers:** `Authorization: Bearer <Cloud Run ID token>` (Cloud Run targets only); `X-ND-Grant: <grant JWT>` (ARCHITECTURE §5.3); `Idempotency-Key: <tool_calls.idempotency_key>`; `traceparent`.
- **Every server returns** `{success: bool, data: object, error: {code, class: transient|permanent, message} | null, preview?: object}`. A missing `success` field counts as `permanent` [T14].

## 7. Admin, knowledge, audit, health, webhooks and demo

**Connectors [T2, U6] (R4):**

| Method and path | Notes |
|---|---|
| `GET /v2/admin/connectors` | Type, name, environment, `is_mock`, enabled, health, `has_credentials` (bool). Never the secret |
| `POST /v2/admin/connectors` | `{type, name, config, environment}` → created disabled |
| `PATCH /v2/admin/connectors/{id}` | `{config?, enabled?}`. Enabling requires credentials and a passing test |
| `PUT /v2/admin/connectors/{id}/credentials` | Write-only `{secret_fields: {…}}` → stored in Secret Manager; the response holds no value |
| `POST /v2/admin/connectors/{id}/test` | Runs the connector's read-only health tool → `{status, detail, checked_at}` |

**Tools, agents, policy, catalogue, kill switch, budget [S2, S3, S11, L3, U7] (R4):**

| Method and path | Notes |
|---|---|
| `GET /v2/admin/tools` | Registry with risk class, owner, rollback, enabled per org |
| `PUT /v2/admin/tools/{name}` | `{enabled}` |
| `GET /v2/admin/agents` | AgentSpecs with the effective allow-list and scopes |
| `PUT /v2/admin/agents/{agent}/permissions` | `{tools: [{name, enabled, scope}]}`. May only narrow the code default (`422 WIDENS_DEFAULT`) |
| `GET /v2/admin/policy`, `GET /v2/admin/policy/versions` | Active policy document and history |
| `PUT /v2/admin/policy` | `{based_on_version, document}` → new version; `409` if stale. Validated against a JSON schema |
| `POST /v2/admin/policy/simulate` | `{tool, target_ref, relationship}` → the decision and rules the engine would give, so admins can test changes (S15) |
| `GET/POST /v2/admin/catalog/resources`, `PATCH/DELETE /v2/admin/catalog/resources/{id}` | `{key, display_name, aliases, connector_id, external_ref, sensitivity, auto_grant, approver_user_id?, owner_user_id?, enabled}` |
| `GET /v2/admin/autonomy` | Kill switch state |
| `POST /v2/admin/autonomy/pause` | `{reason}` [S11]. Effective for the next executor step (ARCHITECTURE §8) |
| `POST /v2/admin/autonomy/resume` | `{reason}` |
| `GET /v2/admin/budget`, `PUT /v2/admin/budget` | `{soft_limit_usd, hard_limit_usd}` [L3]. U10 (screen) is v2.1; the API ships in v2.0 |
| `GET /v2/admin/usage?month=` | Spend, calls, tokens by route and model [L3] |
| `GET/PUT /v2/admin/sla` | Per-priority ack and resolve minutes [C12] |
| `GET/POST/DELETE /v2/admin/inbound-sources` | Alertmanager and Grafana sources. `POST` returns the webhook URL and the secret **once** [C2] |

**Knowledge [K3, K5, K8, K11, U8] (R4; R2 may upload):**

| Method and path | Notes |
|---|---|
| `POST /v2/admin/kb/documents` | Multipart file or `{url}`, plus `{doc_key?, doc_type, title?, owner?, effective_date?, systems?}` → `202 {document_id, version, status: processing}`. A `doc_key` already in use creates a new version |
| `GET /v2/admin/kb/documents` | `?status=&doc_type=&q=` |
| `GET /v2/admin/kb/documents/{id}` | Metadata, scan result, chunk count |
| `GET /v2/admin/kb/documents/{doc_key}/versions` | Version history |
| `POST /v2/admin/kb/documents/{id}/release` | Release from quarantine, `{reason}` (audited, sets `reviewed_by`) |
| `POST /v2/admin/kb/documents/{id}/reject` | Reject a quarantined document |
| `DELETE /v2/admin/kb/documents/{id}` | Retire; the previous version is **not** re-activated automatically |
| `GET /v2/admin/kb/gaps`, `PATCH /v2/admin/kb/gaps/{id}` | `{status, addressed_by_document_id?}` |

**Changed from v1:** `/admin/kb`, `/admin/kb/upload` and `/admin/kb/{doc_id}` are replaced by the routes above.

**Audit [S9, S10, U12] (R4; R5 in v2.1):**

| Method and path | Notes |
|---|---|
| `GET /v2/audit/events` | Filters `from`, `to`, `actor_id`, `action`, `ticket_id`, `object_type` |
| `GET /v2/audit/verify` | `{ok, checked_rows, head_seq, first_broken_seq?, verified_at}` |
| `GET /v2/audit/export.csv` | Same filters, streamed |
| `POST /v2/audit/events/{seq}/rollback` | Only for `tool.call.succeeded` events whose tool has a rollback. Creates a rollback run under the policy engine (it may need approval) → `202 {ticket_id}` [S9] |

**Health and metrics [L5, O3]:**

| Method and path | Auth | Response |
|---|---|---|
| `GET /health` | none | Liveness: `{status: "ok"}` |
| `GET /health/deep` (changed) | R4 session, or `Authorization: Bearer <INTERNAL_HEALTH_TOKEN>` | `200 {status: "ok", checks: {database: {status, latency_ms}, redis: {status, latency_ms}, queue: {status, oldest_seconds}, worker: {status, last_seen_seconds}, classifier: {status}}}`. `503` with the same checks as the error detail if any isn't `ok`; the queue is `slow` after 600 s; the classifier is `not_loaded` if a worker runs without its compiled file or refused to start because of it in the last 15 min. Never names a host or a connection string. `llm` comes with B3 and `connectors` with B4 [L5] |
| `GET /metrics` | internal network only | Prometheus format [O3] |

**Webhooks [C2, C8]:**

| Method and path | Auth | Notes |
|---|---|---|
| `POST /v2/webhooks/alertmanager/{source_id}` | `Authorization: Bearer <source secret>` (Alertmanager `http_config`) | Accepts the Alertmanager v4 webhook body. Each alert becomes one intake event, de-duplicated per DATA_MODEL §3.2. Returns `202 {accepted, duplicates}`. Unknown source or bad secret → `401` with no detail |
| `POST /v2/webhooks/grafana/{source_id}` | `X-Grafana-Signature` HMAC-SHA256 or a bearer | Grafana alerting webhook body, mapped to the same intake event |

**Public demo [D1–D4, U13]** (no auth; per-IP limits and a challenge token):

| Method and path | Notes |
|---|---|
| `POST /v2/demo/sessions` | `{challenge_token}` → `201 {org_id, expires_at, accounts: {requester: {sign_in_url}, approver: {sign_in_url}}, queue_position?}`. The sign-in URLs are one-time and short-lived. `202` with `queue_position` when the lease pool is full (Q12) |
| `GET /v2/demo/scenarios` | Demo JWT. The three D4 scenarios, with steps and status |
| `POST /v2/demo/chaos/{scenario}` | Demo JWT (requester). `scenario ∈ kill_pod|bad_deploy|memory_leak|full_disk|failing_dependency` (D2). Acts only on the org's leased sandbox namespace. Capped (`429 DEMO_CAP_REACHED`) |

**A2A and MCP (changed):**

- **Built in B2:** the API passes each question to a worker over Redis and waits for the answer. Callers see no change, except `503 QUEUE_UNAVAILABLE` while Redis is down. The rest of this list is v2.1.
- `/tasks/send` and `/tasks/sendSubscribe` accept an API key with the `a2a` scope instead of the single `A2A_API_KEY`. Each task becomes a normal intake event (`source.type = a2a`).
- `mcp-knowledge` (Streamable HTTP) needs an API key with `knowledge:read`. The agent card at `/.well-known/agent.json` documents the key auth.

## 8. Error codes

| Code | HTTP | When |
|---|---|---|
| `UNAUTHENTICATED` | 401 | Missing or invalid token or key |
| `FORBIDDEN` | 403 | Role or scope missing |
| `SEPARATION_OF_DUTIES` | 403 | Requester or plan author tries to approve |
| `NOT_FOUND` | 404 | Includes another org's resources |
| `PLAN_CHANGED` | 409 | `plan_hash` or `based_on_version` isn't current |
| `APPROVAL_CLOSED` | 409 | Approval decided, expired or superseded |
| `INVALID_TICKET_STATUS` | 409 | Action not valid in the current status |
| `ALREADY_HANDLED` | 409 | DLQ retry of a ticket that is no longer `failed` |
| `IDEMPOTENCY_KEY_REUSED` | 422 | Same `Idempotency-Key`, different body |
| `QUEUE_UNAVAILABLE` | 503 | The request needs Redis and it is down |
| `WIDENS_DEFAULT` | 422 | An admin tried to widen an agent's tool permissions |
| `VALIDATION_ERROR` | 422 | Body schema |
| `ATTACHMENT_REJECTED` | 422 | Type, size or content check failed |
| `RATE_LIMITED`, `DEMO_CAP_REACHED` | 429 | |
| `AUTONOMY_PAUSED` | 409 | Analyst `resume` while the kill switch is on (reads still work) |
| `BUDGET_EXHAUSTED` | 409 | Resume or new AI work when the hard limit is reached |

## 9. Removed or replaced v1 endpoints (removed in M24, after the frontend has moved)

| v1 | v2 |
|---|---|
| `POST /tickets`, `GET /tickets`, `GET /tickets/{id}`, `GET /tickets/summary` | `/v2/tickets…` |
| `POST /tickets/{id}/confirm-action` | `/v2/tickets/{id}/confirm` and `/decline` |
| `POST /tickets/{id}/cancel`, `/comments` | `/v2/tickets/{id}/cancel`, `/messages` |
| `WS /ws/{ticket_id}` | `WS /v2/ws/tickets/{id}` |
| `/admin/tickets…`, `/admin/tickets/{id}/approve`, `/reject`, `/comments` | `/v2/queue`, `/v2/approvals…`, `/v2/tickets/{id}/notes` |
| `/admin/kb…` | `/v2/admin/kb…` |
| `/admin/stats` | Kept until O7 and U11 (v2.1) replace it |
| Mock enterprise API on :8001 (`/itsm/*`, `/hr/*`, `/iam/*`) | `mcp_servers/mocks/` with the real tool names; tests and offline demo only [T13] |
