# NeuraDesk v2: data model

Dec 15, 2026. All new and changed tables for the v2.0 features in [FEATURES.md](FEATURES.md), with Postgres types. Design context is in [ARCHITECTURE.md](ARCHITECTURE.md) and conflicts in [RECONCILE.md](RECONCILE.md). Milestones (M-nn) are in [ROADMAP.md](ROADMAP.md).

## 1. Conventions

- **Postgres only** (RC-09, Q4). Postgres 16 on Cloud SQL [P3], with pgvector ≥ 0.8 (check at M11).
- **IDs:** `varchar(36)` UUID text, matching the existing tables. `bigint` identity for high-volume append-only tables (`run_events`, `audit_events`, `llm_calls`, `outbox`).
- **Times:** `timestamptz`, UTC. Every table has `created_at timestamptz not null default now()`, which isn't repeated below.
- **Org scoping:** every org-owned row has `org_id varchar(36) not null references organizations(id) on delete cascade`, except `audit_events`, which never cascades (§4).
- **Enumerations:** `varchar` with a `CHECK` constraint, not Postgres `ENUM`, so adding a value is a simple migration.
- **Payloads:** JSON columns are `jsonb` and **redacted before write** (`core/redaction.py`, S13). No secret is ever stored in Postgres; connectors store a Secret Manager reference [P6].
- **Migrations:** every migration is Alembic, reviewed, and reversible, except the single contract migration in §5.4 [P9].

### 1.1 What v2.0 creates under option D (Decision 10)

This document designs all 94 features of Decision 1. Under option D, v2.0 creates only the tables below, in six revisions that replace the numbering in §5.1 for v2.0. The §5.1 revisions for the rest follow in v2.1, with the same backfill and verification rules.

| # | Revision | Milestone | Creates or changes |
|---|---|---|---|
| 1 | `v2_01_audit` | B2 | `audit_chain_heads`, `audit_events`, trigger, grants, maintenance role; backfill as §5.1 row 2 |
| 2 | `v2_02_queue_intake` | B2 | `outbox`, `processed_messages`, `inbound_sources`, `inbound_events`, `org_controls`; `tickets.kind`, `source`, `requester_type`, `inbound_source_id`, `dedup_key` |
| 3 | `v2_03_llm` | B3 | `llm_calls`, `org_budgets` |
| 4 | `v2_04_runs_tools` | B4 | `runs`, `run_events`, `plans`, `plan_steps`, `tool_versions`, `connectors` (platform-level rows only, `org_id` null), `tool_calls`, `external_identities`; `tickets.current_run_id`; status `CHECK` and mapping; `action_executions` → `tool_calls`; LangGraph checkpointer `setup()` |
| 5 | `v2_05_roles_policy` | B5 | `user_roles` (with backfill), `org_policies`, `resource_catalog`, `policy_decisions`, `approvals`; pending actions converted (§5.1 row 7) |
| 6 | `v2_06_demo` | B11 | `organizations.is_demo` (for the one shared demo org); `sandbox_leases` with `resource_type` also allowing `'demo_seat'` |

**Deferred to v2.1:**

- **Tables:** `api_keys`, `ticket_messages` (v1 `ticket_comments` stays in use), `attachments`, `sla_policies`, `kb_documents`, `kb_chunks`, `kb_document_tools`, `kb_gaps`, `feedback`, `org_tool_settings`, `agent_tool_grants` (S3 uses the code default allow-lists).
- **`tickets` columns:** `api_key_id`, `impact`, `urgency`, the SLA columns, `ci_ref` (the incident agent keeps the CI in run state and in the ServiceNow record), `assignee_user_id`, `parent_ticket_id`, `external_system` and `external_id`. The ServiceNow number is stored in run state and on the audit event in v2.0.
- **Migrations:** the `org_configs` secrets move, and the contract migration (§5.4).

Postgres-only (Q4): from B1, tests and CI run against Postgres 16 in Docker.

## 2. Unchanged tables

`invites`, `token_blocklist`, `user_sessions` and `admin_events` are unchanged.

Five existing tables are **deprecated**: kept and read-only during the transition, then dropped by the contract migration (§5.4):

| Table | Replaced by |
|---|---|
| `ticket_comments` | `ticket_messages` |
| `org_knowledge_docs` | `kb_documents` |
| `action_executions` | `tool_calls` |
| `org_configs` | `connectors`, `org_policies` |
| `alembic_version` | — (stays) |

## 3. New and changed tables

### 3.1 Identity and organisations [R1–R4, R6, S11, D1]

**`organizations` (changed)**

| Column | Type | Notes |
|---|---|---|
| `is_demo` | `boolean not null default false` | D1 |
| `demo_expires_at` | `timestamptz null` | D3. `CHECK (is_demo or demo_expires_at is null)` |
| `demo_caps` | `jsonb null` | D3: `{tickets, chaos_runs, llm_usd}` |

Index: `ix_org_demo_expiry (demo_expires_at) where is_demo`.

**`users` (changed)**: `role` is kept and kept in sync until the contract migration. It is no longer read for permissions after M2.

**`user_roles` (new)** [R1–R4; R5 and R7 reserved for v2.1]

| Column | Type | Notes |
|---|---|---|
| `user_id` | `varchar(36) not null references users(id) on delete cascade` | |
| `org_id` | `varchar(36) not null` | |
| `role` | `varchar(20) not null` | `CHECK (role in ('requester','agent','approver','admin','auditor','operator'))`. `auditor` (R5) and `operator` (R7) are accepted by the schema but not granted in v2.0 |
| `granted_by` | `varchar(36) null references users(id)` | |

PK `(user_id, org_id, role)`. Index `ix_user_roles_org_role (org_id, role)`.

**`api_keys` (new)** [R6, C4]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `name` | `varchar(100) not null` | |
| `prefix` | `varchar(12) not null unique` | Shown in the UI; used for lookup |
| `key_hash` | `bytea not null` | HMAC-SHA256 of the full key with a server pepper from Secret Manager |
| `scopes` | `text[] not null` | `tickets:write`, `tickets:read`, `knowledge:read`, `a2a`, `webhooks` |
| `created_by` | `varchar(36) not null references users(id)` | |
| `expires_at`, `last_used_at`, `revoked_at` | `timestamptz null` | |

Index `ix_api_keys_org (org_id) where revoked_at is null`.

**`external_identities` (new)** [T4, Principle 3]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `user_id` | `varchar(36) not null references users(id) on delete cascade` | |
| `connector_id` | `varchar(36) not null references connectors(id) on delete cascade` | |
| `external_id` | `varchar(255) not null` | Okta user id |
| `link_method` | `varchar(20) not null` | `CHECK in ('admin','verified_email','demo_lease')` |
| `linked_by` | `varchar(36) null` | |
| `verified_at` | `timestamptz not null` | |

Unique `(connector_id, external_id)` and `(user_id, connector_id)`. Ticket text can never create a row here.

**`org_controls` (new)** [S11]

| Column | Type | Notes |
|---|---|---|
| `org_id` | `varchar(36) pk` | |
| `autonomy_paused` | `boolean not null default false` | Kill switch |
| `paused_by` | `varchar(36) null` | |
| `paused_at` | `timestamptz null` | |
| `reason` | `text null` | |

The platform-wide switch is a config flag, not a row.

### 3.2 Intake [C1, C2, C4, C8, C10, C12]

**`tickets` (changed)**

| Column | Type | Notes |
|---|---|---|
| `kind` | `varchar(12) not null default 'request'` | `CHECK in ('request','question','incident')` |
| `source` | `varchar(20) not null default 'portal'` | `CHECK in ('portal','api','alert','a2a','servicenow','slack','email')` (the last three are v2.1) |
| `requester_type` | `varchar(12) not null default 'user'` | `CHECK in ('user','integration')`. `user_id` stays not null for users. Integration tickets set `user_id` to the org's system user and `api_key_id` or `inbound_source_id` |
| `api_key_id` | `varchar(36) null references api_keys(id)` | |
| `inbound_source_id` | `varchar(36) null references inbound_sources(id)` | |
| `external_system`, `external_id` | `varchar(30) null`, `varchar(255) null` | Linked ServiceNow record (T3) |
| `priority` | changed values | `P1`–`P4`. Backfill: CRITICAL→P1, HIGH→P2, MEDIUM→P3, LOW→P4 |
| `impact`, `urgency` | `smallint null` | `CHECK between 1 and 3` [C12] |
| `sla_ack_due_at`, `sla_resolve_due_at`, `acknowledged_at`, `sla_breached_at` | `timestamptz null` | C12 |
| `ci_ref` | `jsonb null` | CMDB CI `{sys_id, name, class}` (T3) |
| `assignee_user_id` | `varchar(36) null references users(id)` | R2 |
| `current_run_id` | `varchar(36) null` | FK to `runs`, `deferrable initially deferred` |
| `parent_ticket_id` | `varchar(36) null references tickets(id)` | Split requests (A1) |
| `dedup_key` | `varchar(255) null` | C8 |
| `status` | changed values | `CHECK in ('queued','running','waiting_requester','awaiting_confirmation','awaiting_approval','paused','resolved','escalated','failed','cancelled')`. Backfill: pending→queued; processing, triaging, retrieving, acting→running |
| `pending_action`, `raw_image_b64` | deprecated | Dropped in §5.4 |

New indexes:

- `ix_tickets_queue (org_id, status, priority, sla_resolve_due_at)`, for U3.
- `ux_tickets_dedup (org_id, dedup_key) where dedup_key is not null and status not in ('resolved','cancelled')`. One open incident per alert key [C8].
- `ix_tickets_external (external_system, external_id)`.

**`ticket_messages` (new)** [C1, A7, A12, U3]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `ticket_id` | `varchar(36) not null` | `ticket_id` FK cascade |
| `author_type` | `varchar(12) not null` | `CHECK in ('requester','ai','agent','system','integration')` |
| `author_id` | `varchar(36) null` | |
| `visibility` | `varchar(10) not null` | `CHECK in ('public','internal')`. Internal notes are never shown to R1 |
| `kind` | `varchar(20) not null` | `CHECK in ('message','clarification_question','clarification_answer','note','resolution')` |
| `body` | `text not null` | |
| `citations` | `jsonb null` | `[{chunk_id, document_id, version}]` (S15) |
| `run_id` | `varchar(36) null` | |

Index `(ticket_id, created_at)`.

**`attachments` (new)** [C10]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `ticket_id` | `varchar(36) not null` | |
| `storage_uri` | `varchar(1000) not null` | GCS object; never served directly; signed URL, 5 min |
| `mime_type` | `varchar(100) not null` | Detected from the bytes, not the header |
| `size_bytes` | `integer not null` | `CHECK (size_bytes <= 10485760)` |
| `sha256` | `bytea not null` | |
| `scan_status` | `varchar(12) not null` | `CHECK in ('pending','clean','rejected')` |
| `extracted_text` | `text null` | OCR, redacted |

Allowed types: PNG, JPEG and PDF. Images are re-encoded (metadata stripped) before storage.

**`inbound_sources` (new)** [C2, C8, R6]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `type` | `varchar(20) not null` | `CHECK in ('alertmanager','grafana')`. `servicenow` waits for C3 (v2.1) |
| `name` | `varchar(100) not null` | |
| `secret_ref` | `varchar(255) not null` | Secret Manager name |
| `enabled` | `boolean not null default true` | |

**`inbound_events` (new)** [C8]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) null` | Null for a portal user without an organisation |
| `source_type`, `source_id` | `varchar(20) not null`, `varchar(36) null` | |
| `external_id` | `varchar(255) not null` | Alert: group key + fingerprint + `startsAt`. API and portal: `<user id>:<Idempotency-Key>`, or the ticket id when no key was sent |
| `received_at` | `timestamptz not null` | |
| `signature_ok` | `boolean not null` | Unsigned or failed events are rejected and never stored |
| `payload` | `jsonb not null` | Redacted normalised event (API §6.1) |
| `ticket_id` | `varchar(36) null` | |
| `outcome` | `varchar(20) not null` | `CHECK in ('created','attached','duplicate','rejected')` |

Unique `(org_id, source_type, external_id)` with `NULLS NOT DISTINCT`, the de-duplication guarantee [C8].

**`sla_policies` (new)** [C12]: `org_id`, `priority` (`CHECK in P1..P4`), `ack_minutes int not null`, `resolve_minutes int not null`; PK `(org_id, priority)`. Defaults are seeded per org.

### 3.3 Runs [A1, A5, A9, A10, A11, U2]

**`runs` (new)**

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | Also the LangGraph `thread_id` |
| `org_id`, `ticket_id` | `varchar(36) not null` | |
| `parent_run_id` | `varchar(36) null references runs(id)` | Supervisor → domain agent |
| `agent` | `varchar(20) not null` | `CHECK in ('supervisor','service_desk','incident','knowledge')` |
| `status` | `varchar(24) not null` | `CHECK in ('queued','running','waiting_requester','waiting_confirmation','waiting_approval','paused_by_analyst','succeeded','handed_off','failed','cancelled','stopped_limit','stopped_budget')` |
| `limits` | `jsonb not null` | A9: `{max_tool_calls, max_tokens, max_cost_usd, max_wall_s}` |
| `tool_calls_used`, `tokens_used` | `integer not null default 0` | |
| `cost_usd` | `numeric(12,6) not null default 0` | |
| `prompt_versions` | `jsonb not null` | `{prompt_id: version}` (L6) |
| `lease_owner` | `varchar(100) null` | |
| `lease_expires_at` | `timestamptz null` | P2 |
| `attempt` | `smallint not null default 1` | |
| `paused_by` | `varchar(36) null` | A11 |
| `trace_id` | `varchar(32) null` | OTel (O1) |
| `langsmith_run_id` | `varchar(36) null` | |
| `started_at`, `ended_at` | `timestamptz null` | |
| `end_reason` | `text null` | |

Indexes `(ticket_id)`, `(status, lease_expires_at)` for the reconciler, and `(org_id, created_at)`.

**`run_events` (new)** [U2, S15]

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint identity pk` | |
| `ticket_id`, `run_id` | `varchar(36) not null` | |
| `seq` | `integer not null` | Per ticket, gap-free; assigned under `select … for update` on `tickets` |
| `type` | `varchar(40) not null` | API §6.3 |
| `payload` | `jsonb not null` | Redacted |

Unique `(ticket_id, seq)`. This is the reconnect-safe timeline: clients resume with `after_seq`.

**LangGraph checkpoint tables** [A10]: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `checkpoint_migrations`, created by `langgraph-checkpoint-postgres` `setup()` in schema **`langgraph`**. The migration job calls `setup()`; Alembic doesn't own these tables. State holds no secrets (Phase 0 #3). Rows for runs ended more than 30 days ago are deleted by the scheduler.

### 3.4 Plans [A6, A11]

**`plans` (new)**

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `run_id` | `varchar(36) not null` | |
| `version` | `integer not null` | |
| `author_type` | `varchar(10) not null` | `CHECK in ('agent','user')` |
| `author_id` | `varchar(36) null` | Set when an analyst or approver edited it (feeds L9) |
| `based_on_plan_id` | `varchar(36) null references plans(id)` | |
| `status` | `varchar(16) not null` | `CHECK in ('proposed','approved','executing','done','failed','rolled_back','superseded','declined')` |
| `plan_hash` | `bytea not null` | SHA-256 of canonical JSON of the ordered steps (tool, version, args, target) |
| `rationale` | `text null` | Shown on the approval card |

Unique `(run_id, version)`.

**`plan_steps` (new)**

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `plan_id` | `varchar(36) not null references plans(id) on delete cascade` | |
| `seq` | `smallint not null` | |
| `tool_name`, `tool_version` | `varchar(100)`, `integer` | FK `(tool_name, tool_version)` → `tool_versions` |
| `args` | `jsonb not null` | Validated against the tool schema before insert |
| `target` | `jsonb not null` | `{kind: person|resource|system, ref, display, relationship: self|other_person|system}` |
| `expected_effect` | `text not null` | |
| `validate_spec`, `rollback_spec` | `jsonb null` | `rollback_spec` is null only if the tool is `irreversible` (`CHECK`) |
| `risk_class` | `varchar(12) not null` | Copied from the spec at plan time |
| `preview` | `jsonb null` | Ansible check-mode output (RC-14) |
| `status` | `varchar(16) not null` | `CHECK in ('pending','running','succeeded','failed','rolled_back','skipped')` |

Unique `(plan_id, seq)`.

### 3.5 Policy [S1, S2, S3, S15]

**`org_policies` (new)** [S2], a versioned policy document per org

| Column | Type | Notes |
|---|---|---|
| `org_id` | `varchar(36) not null` | |
| `version` | `integer not null` | |
| `document` | `jsonb not null` | Overrides: auto-grant list, sensitivity defaults, approval expiry, limits, budgets (§3.8) |
| `created_by` | `varchar(36) not null` | |
| `active` | `boolean not null` | |

PK `(org_id, version)`; unique `(org_id) where active`. A change is a new version (audited), never an update.

**`resource_catalog` (new)** [S2], replacing `RESOURCE_CATALOG` and `AUTO_GRANT_RESOURCES` in `core/config.py`

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `key` | `varchar(100) not null` | e.g. `finance-drive` |
| `display_name` | `varchar(200) not null` | |
| `aliases` | `text[] not null default '{}'` | Used by target resolution |
| `connector_id` | `varchar(36) not null references connectors(id)` | |
| `external_ref` | `varchar(255) not null` | e.g. `ext:okta:group:00g…` |
| `sensitivity` | `varchar(12) not null` | `CHECK in ('low','medium','high','restricted')` |
| `auto_grant` | `boolean not null default false` | `CHECK (not auto_grant or sensitivity = 'low')` |
| `approver_user_id` | `varchar(36) null references users(id)` | Null means the org's approver group |
| `owner_user_id` | `varchar(36) null` | |
| `enabled` | `boolean not null default true` | |

Unique `(org_id, key)`. GIN index on `aliases`.

**`agent_tool_grants` (new)** [S3]: `org_id`, `agent`, `tool_name`, `scope jsonb not null default '{}'`, `enabled bool`. PK `(org_id, agent, tool_name)`. Rows can only **narrow** the code default (`AgentSpec.tool_allow_list`); the executor intersects both sets.

**`policy_decisions` (new)** [S1, S15]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `plan_step_id` | `varchar(36) not null` | |
| `plan_hash` | `bytea not null` | |
| `policy_version` | `integer not null` | |
| `engine_version` | `varchar(20) not null` | Code version of the rule table |
| `inputs` | `jsonb not null` | `{risk_class, sensitivity, blast_radius, relationship, environment, kill_switch}` |
| `rules_fired` | `text[] not null` | e.g. `{P-HIGH,P-SENS-HIGH}` |
| `decision` | `varchar(10) not null` | `CHECK in ('auto','confirm','approve','deny')` |
| `reason` | `text not null` | Plain-language, shown to the requester and approver |
| `approver_scope` | `jsonb null` | `{user_id}` or `{role: 'approver'}` |
| `expires_at` | `timestamptz null` | |

Index `(plan_step_id)`.

### 3.6 Approvals [S4, R3]

**`approvals` (new)**, covering requester confirmations and approver approvals

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `ticket_id`, `run_id`, `plan_id` | `varchar(36) not null` | |
| `plan_hash` | `bytea not null` | The approver approves this exact hash |
| `step_ids` | `varchar(36)[] not null` | Steps covered |
| `kind` | `varchar(12) not null` | `CHECK in ('confirmation','approval')` |
| `requester_user_id` | `varchar(36) not null` | Copied from the ticket |
| `plan_author_id` | `varchar(36) null` | Set when a person edited the plan |
| `eligible_scope` | `jsonb not null` | |
| `no_eligible_approver` | `boolean not null default false` | |
| `status` | `varchar(12) not null` | `CHECK in ('pending','approved','declined','expired','superseded','cancelled')` |
| `decided_by` | `varchar(36) null references users(id)` | |
| `decided_at` | `timestamptz null` | |
| `decision_reason` | `text null` | |
| `expires_at` | `timestamptz not null` | |
| `escalated_at` | `timestamptz null` | |

Constraints (separation of duties in the database as well as in code):

- `CHECK (kind = 'confirmation' or decided_by is null or decided_by <> requester_user_id)`
- `CHECK (decided_by is null or plan_author_id is null or decided_by <> plan_author_id)`
- `CHECK (kind = 'approval' or decided_by is null or decided_by = requester_user_id)`: only the requester confirms their own action
- `CHECK (status <> 'declined' or decision_reason is not null)`

Unique `(plan_id, kind) where status = 'pending'`. Indexes `(org_id, status, expires_at)` for U4 and the reconciler.

The role check (decider holds R3 in this org, or is the named approver) needs a join, so it lives in the API transaction, which locks the approval row `for update`.

### 3.7 Tools and connectors [T1, T2, T13, T14]

**`tool_versions` (new)** [T1], a mirror of `tools/specs/*.yaml`, upserted at worker start

| Column | Type | Notes |
|---|---|---|
| `name`, `version` | `varchar(100)`, `integer` | PK |
| `server` | `varchar(50) not null` | |
| `risk_class` | `varchar(12) not null` | `CHECK in ('read','low','high','irreversible')` |
| `spec` | `jsonb not null` | Full spec |
| `spec_sha256` | `bytea not null` | The worker refuses to start if a loaded spec with the same name and version has a different hash: versions are immutable |
| `retired_at` | `timestamptz null` | |

**`connectors` (new)** [T2, T13, P6]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) null` | Null = platform-owned (demo, D1) |
| `type` | `varchar(30) not null` | `CHECK in ('servicenow','okta','slack','smtp','kubernetes','ansible','powershell','observability')` |
| `name` | `varchar(100) not null` | |
| `config` | `jsonb not null` | Non-secret: instance URL, namespace |
| `secret_ref` | `varchar(255) null` | Secret Manager resource name, or `local:<name>` in dev. Null → the connector can't be enabled (`CHECK (not enabled or secret_ref is not null or is_mock)`) |
| `environment` | `varchar(12) not null` | `CHECK in ('sandbox','demo','production')` |
| `is_mock` | `boolean not null default false` | T13; the worker refuses mocks when `APP_ENV=production` |
| `enabled` | `boolean not null default false` | |
| `health_status` | `varchar(12) null` | `ok`, `degraded`, `failing`, `unknown` |
| `health_checked_at` | `timestamptz null` | |
| `health_detail` | `text null` | |

Unique `(org_id, type, name)`. A shared connector is usable by an org only through a `sandbox_leases` row (§3.10).

**`org_tool_settings` (new)** [T2]: `org_id`, `tool_name`, `enabled bool not null`; PK `(org_id, tool_name)`.

**`tool_calls` (new)** [T14, S9], replacing `action_executions`

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `run_id` | `varchar(36) not null` | |
| `plan_step_id` | `varchar(36) null` | Null for agent read calls outside a plan |
| `purpose` | `varchar(10) not null` | `CHECK in ('read','act','validate','rollback','preview')` |
| `tool_name`, `tool_version` | | |
| `connector_id` | `varchar(36) not null` | |
| `idempotency_key` | `varchar(128) not null unique` | |
| `policy_decision_id`, `approval_id` | `varchar(36) null` | `CHECK (purpose in ('read','validate','preview') or policy_decision_id is not null)` |
| `attempt` | `smallint not null` | |
| `status` | `varchar(20) not null` | `CHECK in ('started','succeeded','failed_transient','failed_permanent','unknown')` |
| `request` | `jsonb not null` | Redacted args |
| `response` | `jsonb null` | Redacted |
| `error_code` | `varchar(50) null` | |
| `latency_ms` | `integer null` | |
| `finished_at` | `timestamptz null` | |

Indexes `(run_id, created_at)` and `(org_id, tool_name, created_at)`.

### 3.8 LLM usage, budgets and feedback [L3, L6, L9]

**`llm_calls` (new)**

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint identity pk` | |
| `org_id` | `varchar(36) null` | Null for platform calls (eval runs) |
| `run_id`, `ticket_id` | `varchar(36) null` | |
| `route` | `varchar(20) not null` | |
| `provider`, `model` | `varchar(50)`, `varchar(100) not null` | |
| `fallback_index` | `smallint not null` | 0 = primary |
| `prompt_id`, `prompt_version` | `varchar(100)`, `integer` | |
| `tokens_in`, `tokens_out` | `integer not null` | |
| `cost_usd` | `numeric(12,6) not null` | |
| `latency_ms` | `integer not null` | |
| `status` | `varchar(16) not null` | `CHECK in ('ok','error','timeout','invalid_output','refused_budget')` |
| `cached` | `boolean not null default false` | |

Indexes `(org_id, created_at)` and `(run_id)`. Monthly partitioning is deferred until volume needs it.

**`org_budgets` (new)** [L3]: `org_id`, `month date` (first day of the month), `soft_limit_usd numeric(10,2)`, `hard_limit_usd numeric(10,2)`, `spent_usd numeric(12,6) not null default 0` (updated in the same transaction as `llm_calls`), `soft_alerted_at timestamptz`. PK `(org_id, month)`. `CHECK (soft_limit_usd <= hard_limit_usd)`. Defaults come from config (TO FILL, Decision 6).

**`feedback` (new)** [L9]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id`, `ticket_id` | `varchar(36) not null` | |
| `message_id` | `varchar(36) null references ticket_messages(id)` | |
| `user_id` | `varchar(36) not null` | |
| `rating` | `smallint not null` | `CHECK in (-1, 1)` |
| `reason` | `varchar(30) null` | `CHECK in ('wrong','incomplete','unsafe','slow','other')` |
| `comment` | `text null` | |

Unique `(user_id, message_id)`. Analyst plan edits are captured by `plans.author_type = 'user'` and joined in the eval export.

### 3.9 Knowledge [K1, K2, K3, K5, K8, K11]

**`kb_documents` (new)**

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `doc_key` | `varchar(100) not null` | Stable logical ID across versions |
| `version` | `integer not null` | |
| `doc_type` | `varchar(12) not null` | `CHECK in ('policy','howto','runbook','sop','known_error')` (K2) |
| `title` | `varchar(255) not null` | |
| `source` | `varchar(10) not null` | `CHECK in ('upload','url','seed','migrated')` |
| `source_uri`, `file_name`, `mime_type` | `varchar` | |
| `original_uri` | `varchar(1000) null` | GCS object |
| `sha256` | `bytea not null` | |
| `owner` | `varchar(200) null` | |
| `effective_date`, `review_date` | `date null` | `review_date` is used by K10 (v2.1) |
| `systems` | `text[] not null default '{}'` | CI and service names, used to find runbooks (RC-16) |
| `status` | `varchar(12) not null` | `CHECK in ('processing','active','superseded','quarantined','rejected','failed')` |
| `scan_result` | `jsonb null` | K11 findings |
| `reviewed_by` | `varchar(36) null` | Admin who released a quarantined document |
| `created_by` | `varchar(36) null` | |
| `superseded_at` | `timestamptz null` | |

Constraints and indexes:

- Unique `(org_id, doc_key, version)`.
- **Unique `(org_id, doc_key) where status = 'active'`**: one live version [K5].
- Indexes `(org_id, status, doc_type)` and GIN on `systems`.

**`kb_chunks` (new)**: the pgvector schema

```sql
CREATE EXTENSION IF NOT EXISTS vector;          -- pgvector >= 0.8

CREATE TABLE kb_chunks (
  id            varchar(36) PRIMARY KEY,
  org_id        varchar(36) NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  document_id   varchar(36) NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  ord           integer     NOT NULL,
  heading_path  text        NOT NULL DEFAULT '',          -- "Access policy > Finance > Requests"
  text          text        NOT NULL,
  token_count   integer     NOT NULL,
  embedding     vector(384) NOT NULL,                      -- dimension of the current embedding model
  embedding_model varchar(100) NOT NULL,
  tsv           tsvector GENERATED ALWAYS AS (
                  setweight(to_tsvector('english', heading_path), 'A') ||
                  setweight(to_tsvector('english', text), 'B')) STORED,
  active        boolean     NOT NULL,                      -- copy of document status = 'active', for index filtering
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (document_id, ord)
);
CREATE INDEX ix_kb_chunks_hnsw ON kb_chunks USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);
CREATE INDEX ix_kb_chunks_tsv   ON kb_chunks USING gin (tsv);
CREATE INDEX ix_kb_chunks_org   ON kb_chunks (org_id, active);

ALTER TABLE kb_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb_chunks FORCE ROW LEVEL SECURITY;
CREATE POLICY kb_chunks_org ON kb_chunks
  USING (org_id = current_setting('app.org_id', true));
-- same ENABLE / FORCE / POLICY on kb_documents
```

Query (one org; the app runs `SET LOCAL app.org_id`, `hnsw.ef_search = 100`, and `hnsw.iterative_scan = relaxed_order` first):

```sql
WITH dense AS (
  SELECT id, row_number() OVER (ORDER BY embedding <=> :q_vec) AS r
  FROM kb_chunks WHERE active ORDER BY embedding <=> :q_vec LIMIT 40),
lex AS (
  SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS r
  FROM kb_chunks, websearch_to_tsquery('english', :q_text) q
  WHERE active AND tsv @@ q ORDER BY ts_rank_cd(tsv, q) DESC LIMIT 40)
SELECT id, sum(1.0 / (60 + r)) AS rrf
FROM (SELECT * FROM dense UNION ALL SELECT * FROM lex) u
GROUP BY id ORDER BY rrf DESC LIMIT 20;      -- then cross-encoder rerank in the worker
```

Notes:

- The app connects as a role that **does not own** the tables, so RLS applies. Migrations run as the owner role.
- Changing the embedding model or its dimension needs a new column, a re-embed job, and an index swap. It is a migration, never a config flip.
- The `'english'` text-search configuration fits v2.0. Hindi and Hinglish (C11, v2.1) will need a `simple` config column.

**`kb_document_tools` (new)** [K2]: `document_id`, `tool_name` (or `playbook:<id>` or `script:<id>`); PK both.

**`kb_gaps` (new)** [K8]

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36) pk` | |
| `org_id` | `varchar(36) not null` | |
| `question_hash` | `bytea not null` | SHA-256 of the normalised question |
| `sample_question` | `text not null` | Redacted |
| `occurrences` | `integer not null default 1` | |
| `best_score` | `real null` | |
| `first_seen_at`, `last_seen_at` | `timestamptz not null` | |
| `status` | `varchar(12) not null` | `CHECK in ('open','addressed','dismissed')` |
| `addressed_by_document_id` | `varchar(36) null` | |

Unique `(org_id, question_hash)`.

### 3.10 Queue, demo and leases [P2, D1, D3]

**`outbox` (new)**: `id bigint identity pk`, `stream varchar(30) not null`, `payload jsonb not null`, `traceparent varchar(55) null`, `published_at timestamptz null`. Indexes: `(id) where published_at is null`, and `(payload ->> 'ticket_id')`, which the reconciler uses to find a ticket's messages. Published rows are deleted after 7 days.

**`processed_messages` (new)**: `consumer varchar(30)`, `message_id varchar(64)`, `processed_at timestamptz`; PK both. Rows are deleted after 7 days. `consumer` is `worker`; `message_id` is the message's `idempotency_key`, which a dead-letter retry keeps.

**`sandbox_leases` (new)** [D1, D3, Q12]

| Column | Type | Notes |
|---|---|---|
| `resource_type` | `varchar(20) not null` | `CHECK in ('okta_user_set','sandbox_namespace')` |
| `resource_key` | `varchar(100) not null` | |
| `org_id` | `varchar(36) null` | Null = free |
| `leased_at`, `expires_at` | `timestamptz null` | |

PK `(resource_type, resource_key)`. Leasing is `UPDATE … WHERE org_id IS NULL … LIMIT 1 FOR UPDATE SKIP LOCKED`.

### 3.11 Episodic memory (v2.1, reserved, not created in v2.0)

`episodes (id, org_id, ticket_id, agent, summary text, embedding vector(384), outcome varchar, created_at)`, with the same RLS and HNSW pattern as `kb_chunks` [A13].

## 4. Audit hash chain [S10]

### 4.1 Tables

**`audit_chain_heads`**: `chain_id varchar(50) pk` (`org:<org_id>` or `platform`), `seq bigint not null`, `head_hash bytea not null`, `updated_at`.

**`audit_events`**

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint identity pk` | |
| `chain_id` | `varchar(50) not null` | |
| `seq` | `bigint not null` | Unique `(chain_id, seq)` |
| `org_id` | `varchar(36) null` | **No FK**, so deleting rows elsewhere never touches the chain |
| `occurred_at` | `timestamptz not null` | Set by the app; part of the hash |
| `actor_type` | `varchar(12) not null` | `CHECK in ('user','agent','integration','system')` |
| `actor_id` | `varchar(100) not null` | User ID, `agent:<name>`, API key ID, or `system:<job>`. **Never an email or name** (RC-25, S14) |
| `action` | `varchar(60) not null` | Dotted: `ticket.created`, `plan.proposed`, `policy.decided`, `approval.approved`, `tool.call.succeeded`, `rollback.ran`, `killswitch.on`, `role.granted`, `connector.updated`, `policy.version_created`, `kb.document.quarantined`, `chain.opened`, `org_chain.closed`, and **`data.read_sensitive`** (Q13). `audit/actions.py` is the full list for what is built, and `audit.append` refuses any other action |
| `object_type`, `object_id` | `varchar(30)`, `varchar(100)` | |
| `ticket_id`, `run_id`, `plan_id`, `approval_id`, `policy_decision_id` | `varchar(36) null` | |
| `reason` | `text null` | Why: policy reason, approver comment |
| `data` | `jsonb not null default '{}'` | Redacted `{before, after, …}` |
| `trace_id` | `varchar(32) null` | Link to traces (S10 "trace link") |
| `hash_version` | `smallint not null default 1` | |
| `prev_hash` | `bytea not null` | |
| `row_hash` | `bytea not null` | |

Indexes `(org_id, occurred_at)`, `(ticket_id)`, `(action, occurred_at)`, `(actor_id, occurred_at)`.

### 4.1a What must be audited (definition of done, Q13)

Every one of these writes an event in the same transaction as the change, or, for reads, before the data is returned:

- **State changes:** tickets, runs, plans, roles, connectors, policy versions, catalogue entries, kill switch, budgets.
- **Policy decisions:** every one, including `auto`, so "why did this run?" has an answer. Action `policy.decided`.
- **Approvals and confirmations:** requested, approved, declined, expired, superseded.
- **Queue:** a dead letter queued again by an admin, `queue.message_retried`.
- **Denials:** `executor.refused` (scope, schema, hash, kill switch, budget, missing grant), `policy.denied`, `auth.forbidden` on approval endpoints (separation-of-duties attempts).
- **Tool calls:** every act, validate, rollback and preview call.
- **Sensitive reads** (`data.read_sensitive`, `object_type` says what was read; the data itself is never copied into the event):
  - Okta user profiles (`okta.user.get`) and group memberships of a person.
  - Kubernetes pod logs and Loki queries.
  - Audit log reads and exports.
  - Ticket attachments and OCR text (v2.1).
  - An admin viewing another member's sessions.
  - Downloading a knowledge document original (v2.1).

**Built in B2:** every state-changing v1 route, v1 approvals and confirmations, `executor.refused` (v1's T13 refusals), `tool.call.started|succeeded|failed`, DLQ retries and audit log reads. `policy.decided` and `policy.denied` come with the policy engine (B5).

**Fail closed:** if the event can't be written, the change isn't made and the action isn't sent. `tool.call.started` is committed before the external call. If the call succeeded but its result can't be recorded, the ticket goes to a person and is never shown as resolved.

### 4.2 Hash rule

```
fields     = every column above except id, prev_hash, row_hash
canonical  = JSON, keys sorted, UTF-8, no insignificant whitespace,
             timestamps as ISO-8601 UTC with microseconds, numbers as strings, nulls kept
row_hash   = SHA-256( prev_hash || canonical )
genesis    : seq = 1, action = 'chain.opened', prev_hash = 32 zero bytes
```

### 4.3 Writing

`audit.append(session, event)` runs **inside the caller's transaction**, so the audited change and its event commit together or not at all:

1. `SELECT seq, head_hash FROM audit_chain_heads WHERE chain_id = :c FOR UPDATE`. This serialises appends per org, not globally (RC-25 change to ADR-0009).
2. Insert the row with `seq + 1`, `prev_hash = head_hash`, and the computed `row_hash`.
3. Update the head.

### 4.4 Protection

- Trigger `audit_events_immutable` `BEFORE UPDATE OR DELETE`, plus a `BEFORE TRUNCATE` trigger: raise, unless `current_user = 'neuradesk_maint'` and `current_setting('neuradesk.audit_maintenance', true) = 'on'`.
- Grants, tested by connecting as each role:

  | Role | `audit_events` | `audit_chain_heads` |
  |---|---|---|
  | `neuradesk_app` | `SELECT, INSERT` | `SELECT, INSERT, UPDATE` |
  | `neuradesk_maint` | `SELECT, INSERT, DELETE` | `SELECT, INSERT, UPDATE, DELETE` |

  The maintenance role is used only by the demo clean-up job and the contract migration; its rights on an org's other tables come with that job (B11). The app still logs in as the database owner until B10, so until then the triggers protect the log, not the grants. A downgrade keeps both roles, because they belong to the server.

- **Verify** (`python -m audit verify [--org]`, `GET /v2/audit/verify`, hourly job): recompute every row in `seq` order. Report the first broken `seq`, compare the last hash with the head, and set the metric `audit_chain_verify_ok` [O5].
- **Anchor (recommended):** the daily job writes all chain heads to a GCS object with a retention lock. Then a rewrite of a whole chain, including its head, is still detectable. It costs about one day; it's in M24, and can be cut.

### 4.5 Deleting a demo org [D3]

The clean-up job, as `neuradesk_maint`:

1. Append `org_chain.closed {org_id, last_seq, head_hash, row_count}` to the **platform** chain.
2. Delete the org's audit rows and head.
3. Delete the org.

The platform chain is never deleted.

### 4.6 Erasure (S14, v2.1)

Audit rows contain IDs only. Erasing a person deletes or anonymises the `users` row; every chain still verifies.

## 5. Migration path from the current schema

The current head is `q7k8l9m0n1o2` (`add_action_executions`). Rules:

- **Expand, then backfill, then contract.** New tables and nullable columns come first. The old columns stay readable until the contract migration, so the previous image keeps working against the new schema. That is what makes a Cloud Run revision rollback safe [P9].
- **Every expand migration has a tested `downgrade`.** CI runs `upgrade head → downgrade base+1 → upgrade head` on Postgres (M1).
- **Backfills are idempotent scripts or migrations that copy and never delete.** Large or external backfills (secrets, GCS uploads, embeddings) are **scripts or jobs**, not Alembic, because migrations must not call external services.
- **Drain before cut-over:** before deploying M8 (the run engine), stop intake and wait until no ticket is in `pending`, `processing`, `triaging`, `retrieving` or `acting`. Tickets in `awaiting_confirmation` or `awaiting_approval` are converted (step 7 below), not drained.

### 5.1 Revisions by milestone

| # | Revision | Milestone | Creates or changes | Backfill |
|---|---|---|---|---|
| 1 | `v2_01_roles_keys` | M2 | `user_roles`, `api_keys` | Every `users` row with an org: `member` → `requester`; `admin` → `requester`, `approver`, `admin` (RC-22) |
| 2 | `v2_01_audit` (built in B2) | M3 | `audit_chain_heads`, `audit_events`, trigger, grants, `neuradesk_maint` role | One `chain.opened` per org and one platform chain. Then `legacy.*` events from existing data, in time order: `tickets.authorized_by/at` → `legacy.approval.approved`; `action_executions` → `legacy.tool.call.*`; `tickets.resolved_by` → `legacy.ticket.resolved`, each with `data.source = 'backfill'`. `services/audit.jsonl` is the mock server's local file: archive it, don't import it |
| 3 | `v2_02_queue_intake` (built in B2, without `api_key_id`) | M4 | `outbox`, `processed_messages`, `inbound_sources`, `inbound_events`, `org_controls`; `tickets.kind`, `source`, `requester_type`, `api_key_id`, `inbound_source_id`, `dedup_key` | `org_controls` row per org (`autonomy_paused = false`); `tickets.kind = 'request'`, `source = 'portal'` |
| 4 | `v2_04_llm` | M5 | `llm_calls`, `org_budgets` | Current-month row per org from config defaults |
| 5 | `v2_05_runs` | M8 | `runs`, `run_events`, `plans`, `plan_steps`, `ticket_messages`; `tickets.current_run_id`, `parent_ticket_id`, `assignee_user_id`; status `CHECK` | Status mapping (§3.2). `ticket_comments` → `ticket_messages` (`kind = 'note'`, `visibility = 'internal'` if `is_admin_note`, else `public`). The migration job calls the LangGraph checkpointer `setup()` in schema `langgraph` |
| 6 | `v2_06_tools` | M9 | `tool_versions`, `connectors`, `org_tool_settings`, `agent_tool_grants`, `tool_calls`, `external_identities` | `action_executions` → `tool_calls` (endpoint → mock tool name, `purpose = 'act'`, status mapped, key kept). `org_configs.itsm_url`, `hr_url`, `iam_url` → disabled `connectors` with `is_mock = true`. **Script** `scripts/v2_move_org_secrets.py` (idempotent, prints names only) moves `smtp_pass` and `slack_webhook_url` into the secret backend and sets `secret_ref`. Until it runs, those connectors stay disabled (fail closed) |
| 7 | `v2_07_policy` | M10 | `org_policies`, `resource_catalog`, `policy_decisions`, `approvals` | Per org: policy v1 from today's `core/config.py` defaults; `resource_catalog` from `RESOURCE_CATALOG`, with `auto_grant` from `AUTO_GRANT_RESOURCES` (each needs an `external_ref`; until an admin maps it to an Okta group the entry is `enabled = false`, fail closed). Each ticket in `awaiting_confirmation` or `awaiting_approval` with `pending_action` → one run (`waiting_*`), plan v1 + steps from `pending_action.calls`, `plan_hash`, and one pending approval. That keeps the Phase 0 guarantee: what was shown is what runs |
| 8 | `v2_08_knowledge` | M11 | `CREATE EXTENSION vector`; `kb_documents`, `kb_chunks`, `kb_document_tools`, `kb_gaps`; RLS policies | `org_knowledge_docs` → `kb_documents` (`doc_key = old id`, `version = 1`, `source = 'migrated'`, `doc_type = 'policy'`, `status = 'processing'`), then one `IngestCommand` per document. The ingest job chunks, embeds and scans; clean documents become `active`. `org_knowledge_docs` stays read-only until the M11 parity eval passes |
| 9 | `v2_09_intake_sla` | M13 | `attachments`, `sla_policies`; `tickets.impact`, `urgency`, SLA columns, `ci_ref`, `external_system`, `external_id`; priority value mapping | `sla_policies` defaults per org. **Script** `scripts/v2_move_screenshots.py`: each `raw_image_b64` not already in GCS (`image_url` null) → GCS object + `attachments` row. Rows that already have `image_url` get an `attachments` row pointing at it |
| 10 | `v2_10_feedback` | M19 | `feedback` | — |
| 11 | `v2_11_demo` | M25 | `organizations.is_demo`, `demo_expires_at`, `demo_caps`; `sandbox_leases` | Lease pool rows from config |

### 5.2 Verification at each step

Each backfill ships with a test that loads a fixture built from a v1 schema dump (synthetic data, Decision 9), runs `upgrade head`, and asserts:

- **Row counts** match: tickets, comments → messages, documents, executions → tool calls.
- **Statuses** map exactly as listed.
- **Chains verify**.
- **Pending confirmations and approvals** still run exactly their stored action.

The local backup in `~/neuradesk-backups/2026-12-14/neuradesk_v1.sql` is **not** used as a fixture, because it may contain personal data.

### 5.3 Production order (M23, M24)

1. Take a Cloud SQL backup, and confirm it with the tested restore [P3].
2. Run the migration job (`alembic upgrade head`).
3. Run the backfill scripts.
4. Deploy the new revision.
5. Run smoke tests.

On a smoke failure, traffic goes back to the previous revision. The schema stays (expand-only), and the previous image keeps working.

### 5.4 Contract migration `v2_99_contract` (after v2.0 has run cleanly for 2 weeks)

Drops:

- `users.role`
- `org_configs` (whole table, after all secrets moved)
- `tickets.raw_image_b64`
- `tickets.pending_action`
- `action_executions`
- `ticket_comments`
- `org_knowledge_docs`

**This migration is irreversible.** Its `downgrade()` raises. It is the only exception to P9, and it runs only after a fresh backup whose restore was tested that day. Flag: P9 says "database migrations reversible". This design meets that for every migration except this one; a data-dropping migration can't be undone except from a backup.
