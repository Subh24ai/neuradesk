# NeuraDesk v2 — Data Model

> 2026-12-08, Phase 0-A. Existing tables are read from `api/models.py` (commit `1bcb516`).
> New tables are **(planned)**; column lists are proposals, and they're fixed when each Phase 1/3 task writes its Alembic migration.
> Decisions: pgvector ADR-0003, Redis ADR-0006, audit ADR-0009, Neo4j ADR-0010.

## 1. Relational model (PostgreSQL 16)

### 1a. Existing tables (10 + `alembic_version`)

| Table | Model | Purpose |
|---|---|---|
| `organizations` | `OrganizationModel` `api/models.py:42` | Tenant; slug and invite code |
| `org_configs` | `OrgConfigModel` `api/models.py:60` | Per-org integration URLs, SMTP, Slack, `custom_categories` |
| `users` | `UserModel` `api/models.py:79` | Account, role (`admin`/`member`, `api/models.py:94`), OTP state |
| `tickets` | `TicketModel` `api/models.py:113` | Employee ticket and final agent result |
| `org_knowledge_docs` | `OrgKnowledgeDocModel` `api/models.py:153` | Org-uploaded policy text (whole document per row) |
| `invites` | `InviteModel` `api/models.py:179` | Single-use invite codes |
| `token_blocklist` | `TokenBlocklistModel` `api/models.py:201` | Revoked JWT ids |
| `user_sessions` | `UserSessionModel` `api/models.py:214` | Active sessions (device, IP) |
| `ticket_comments` | `TicketCommentModel` `api/models.py:234` | Admin notes and comments |
| `admin_events` | `AdminEventModel` `api/models.py:255` | Durable SSE feed for admins |

### 1b. ER diagram — existing + planned

Planned tables have `_P` in their comment line. FK = foreign key, UK = unique.

```mermaid
erDiagram
  organizations ||--o| org_configs : has
  organizations ||--o{ users : has
  organizations ||--o{ tickets : has
  organizations ||--o{ org_knowledge_docs : has
  organizations ||--o{ invites : has
  users ||--o{ tickets : submits
  users ||--o{ user_sessions : has
  users ||--o{ invites : creates
  tickets ||--o{ ticket_comments : has
  users ||--o{ ticket_comments : writes

  organizations ||--o{ incidents : "has (planned)"
  tickets |o--o| incidents : "may open (planned)"
  incidents ||--o{ plans : "planned"
  plans ||--o{ plan_steps : "planned"
  plan_steps ||--o| approvals : "planned"
  users ||--o{ approvals : "decides (planned)"
  plan_steps |o--o| change_records : "planned"
  organizations ||--o{ audit_chain : "planned"
  organizations ||--o{ documents : "planned"
  documents ||--o{ chunks : "planned"
  organizations ||--o{ vendors : "planned"
  vendors ||--o{ documents : "planned"
  vendors ||--o{ findings : "planned"
  findings }o--o{ chunks : "cites (planned)"
  vendors ||--o{ reviews : "planned"
  users ||--o{ reviews : "reviews (planned)"
  prompt_versions ||--o{ llm_calls : "planned"
  eval_runs }o--|| prompt_versions : "planned"

  organizations {
    string id PK
    string name
    string slug UK
    string invite_code UK
    datetime created_at
  }
  org_configs {
    string org_id PK,FK
    string itsm_url
    string hr_url
    string iam_url
    string smtp_host
    text smtp_user "Fernet-encrypted (P0-S1)"
    text smtp_pass "Fernet-encrypted (P0-S1)"
    int smtp_port
    text custom_categories
    text slack_webhook_url "Fernet-encrypted (P0-S1)"
  }
  users {
    string id PK
    string email UK
    string hashed_password "bcrypt"
    string first_name
    string last_name
    string org_id FK
    string role "admin|member today; +viewer,operator,approver planned"
    bool is_verified
    bool is_active
    string otp
    datetime otp_expires_at
    int otp_attempts
    datetime created_at
  }
  tickets {
    string id PK
    string user_id FK
    string org_id FK
    text raw_text
    text raw_image_b64
    string channel
    string status
    string category
    string intent
    float confidence
    text resolution
    text escalation_reason
    text admin_note
    string assignee_group
    string priority
    string resolved_by FK
    string image_url
    string trace_url
    datetime created_at
    datetime updated_at
  }
  org_knowledge_docs {
    string id PK
    string org_id FK
    string title
    text content
    string source_type
    string file_name
    datetime created_at
    datetime updated_at
  }
  invites {
    string id PK
    string org_id FK
    string code UK
    string created_by FK
    string note
    datetime used_at
    string used_by_email
    datetime expires_at
    datetime created_at
  }
  token_blocklist {
    string jti PK
    datetime revoked_at
    datetime expires_at
  }
  user_sessions {
    string jti PK
    string user_id FK
    datetime created_at
    datetime expires_at
    string user_agent
    string ip_address
  }
  ticket_comments {
    string id PK
    string ticket_id FK
    string user_id FK
    text content
    bool is_admin_note
    datetime created_at
  }
  admin_events {
    int id PK
    string org_id "indexed, no FK"
    text payload
    datetime created_at
  }

  incidents {
    uuid id PK
    string org_id FK
    string source "alert|ticket|manual"
    string ticket_id FK
    string alert_fingerprint UK
    string servicenow_sys_id
    string ci_id "CMDB CI"
    string status "open|diagnosing|awaiting_approval|executing|validating|resolved|escalated|rolled_back"
    string severity
    text summary
    jsonb diagnosis
    string trace_id
    datetime opened_at
    datetime resolved_at
  }
  plans {
    uuid id PK
    uuid incident_id FK
    int version
    string created_by "agent|user id"
    string prompt_version_id FK
    string status "draft|approved|rejected|superseded"
    datetime created_at
  }
  plan_steps {
    uuid id PK
    uuid plan_id FK
    int seq
    string tool "mcp server.tool"
    jsonb args
    text expected_effect
    string risk "auto|low|high|deny"
    string rollback_tool
    jsonb rollback_args
    float timeout_s
    string status "pending|approved|running|succeeded|failed|rolled_back|skipped"
    jsonb result
  }
  approvals {
    uuid id PK
    uuid plan_step_id FK
    string subject_type "plan_step|ticket|review"
    string decided_by FK
    string decision "approved|edited|rejected"
    jsonb edited_args
    text reason
    datetime decided_at
  }
  change_records {
    uuid id PK
    uuid plan_step_id FK
    string servicenow_sys_id UK
    string state
    datetime created_at
    datetime closed_at
  }
  audit_chain {
    bigint seq PK
    string org_id
    string actor_type "user|agent|system"
    string actor_id
    string action
    string subject_type
    string subject_id
    jsonb payload_redacted
    bytea prev_hash
    bytea row_hash UK
    datetime created_at
  }
  prompt_versions {
    string id PK "pack/prompt@semver"
    string pack
    string prompt_id
    string version
    string sha256
    string git_commit
    datetime created_at
  }
  eval_runs {
    uuid id PK
    string suite "triage|ragas|kb_coverage|ops_golden|vendor_golden|load"
    string prompt_version_id FK
    string model
    string git_commit
    jsonb metrics
    bool passed
    datetime started_at
    datetime finished_at
  }
  llm_calls {
    uuid id PK
    string org_id
    string run_id
    string pack
    string node
    string model
    string prompt_version_id FK
    int input_tokens
    int output_tokens
    numeric cost_usd "computed from gateway price table"
    int latency_ms
    bool cache_hit
    string status
    datetime created_at
  }
  vendors {
    uuid id PK
    string org_id FK
    string name
    string website
    string owner_user_id FK
    string risk_tier
    date next_review_due
    datetime created_at
  }
  documents {
    uuid id PK
    string org_id FK
    uuid vendor_id FK "null for KB docs"
    string kind "policy|runbook|sop|soc2|questionnaire|contract|privacy"
    string title
    string file_name
    string sha256
    int version
    string storage_uri
    datetime retain_until
    datetime created_at
  }
  chunks {
    uuid id PK
    uuid document_id FK
    string org_id "denormalised for filter"
    int page
    int ordinal
    text content
    vector embedding "pgvector, dim = embed model"
    tsvector content_tsv "Postgres FTS"
    string kind "doc|episode"
  }
  findings {
    uuid id PK
    uuid vendor_id FK
    uuid assessment_run_id
    string domain "security|privacy|contract"
    string title
    string severity
    text rationale
    uuid[] cited_chunk_ids
    bool verified "claim verifier passed"
    datetime created_at
  }
  reviews {
    uuid id PK
    uuid vendor_id FK
    uuid assessment_run_id
    string reviewer_id FK
    string decision "accepted|overridden|reassess"
    text reason "required when overridden"
    string final_risk_tier
    datetime decided_at
  }
```

Also planned (small, from the event model): `processed_events(idempotency_key PK, stream, processed_at)`.

### 1c. Migration history (Alembic)

```mermaid
flowchart LR
  rb[0a0b0c0d0e0f<br/>baseline: 6 core tables] --> r0[98496fd33522<br/>initial: indexes only]
  r0 --> r1[a1b2c3d4e5f6<br/>tickets.raw_image_b64]
  r1 --> r2[b2c3d4e5f6a7<br/>users names] --> r3[c3d4e5f6a7b8<br/>invites]
  r3 --> r4[847b88985b83<br/>kb source_type, file_name] --> r5[e5f6a7b8c9d0<br/>tickets assignee, priority]
  r5 --> r6[f6a7b8c9d0e1<br/>status width 30] --> r7[g7a8b9c0d1e2<br/>token_blocklist]
  r7 --> r8[h8b9c0d1e2f3<br/>tickets.image_url] --> r9[i9c0d1e2f3g4<br/>org slack webhook]
  r9 --> r10[j0d1e2f3g4h5<br/>user_sessions] --> r11[k1e2f3g4h5i6<br/>otp_attempts, admin_events]
  r11 --> r12[l2f3g4h5i6j7<br/>session device info] --> r13[m3g4h5i6j7k8<br/>users.is_active] --> r14[n4h5i6j7k8l9<br/>drop redundant invites_code_key]
  r14 --> r15[o5i6j7k8l9m0<br/>encrypt org_configs secrets = head]
```

**Baseline (P0-M1).** `alembic/versions/0a0b0c0d0e0f_baseline_core_tables.py` is the root of the chain. It creates
`organizations`, `users`, `org_configs`, `tickets`, `org_knowledge_docs` and `ticket_comments` in their shape
*before* `98496fd33522`: the columns and indexes later revisions add are left out, so nothing is created twice
(the revision's docstring lists each one). `alembic upgrade head` builds the full schema on an empty database,
and `alembic downgrade base` removes it. `tests/test_migrations.py` checks upgrade → schema equals
`Base.metadata` (tables, columns, indexes, types via `compare_metadata`) → downgrade → empty → upgrade again,
on SQLite (and on Postgres when `TEST_POSTGRES_URL` is set). `f6a7b8c9d0e1` uses `batch_alter_table`, because
SQLite has no `ALTER COLUMN TYPE`. The Postgres run found that `c3d4e5f6a7b8` gave `invites.code` an extra unique
constraint (`invites_code_key`) next to the model's unique index `ix_invites_code`; `c3d4…` is fixed for fresh
databases and `n4h5i6j7k8l9` drops the constraint from Postgres databases that already have it (downgrade is a
no-op: the index still enforces uniqueness).

**Secrets encrypted at rest (P0-S1).** `o5i6j7k8l9m0` turns `org_configs.smtp_user`, `smtp_pass` (VARCHAR 255)
and `slack_webhook_url` (VARCHAR 500) into TEXT, because a Fernet token is about 1.4× the plaintext plus ~100
characters, and encrypts every non-null value that is not already a valid token. The ORM type is the generic
`EncryptedString` (`core/db_types.py`): the database holds ciphertext, Python code sees plaintext, and NULL stays
NULL. The upgrade stops before any change when values need encrypting and `NEURADESK_ENCRYPTION_KEY` is unset; the
downgrade decrypts, checks the old widths and narrows the columns back. `tests/test_migrations.py` covers plaintext
row → ciphertext → ORM plaintext → downgrade → plaintext, the missing-key error, and no double encryption.

**Existing databases are stamped, never re-created.** A database stamped at any revision never runs the
baseline (it is an ancestor of every existing revision). `scripts/migrate_db.py` handles three states:
empty → `alembic upgrade head`; versioned → `alembic upgrade head`; unversioned with tables (built by the
app's startup `create_all` before P0-M2) → create missing tables; if every model column exists, run the data
migrations listed in `_DATA_MIGRATIONS` (stamp the revision before each one, upgrade to it; today only the P0-S1
encryption) and stamp head, otherwise stop and list the missing columns. Stamping straight to head would have left
plaintext secrets in place. On Postgres the whole run holds an advisory lock (`MIGRATION_LOCK_KEY`), so parallel runs
are serialised (`tests/test_startup_schema.py::test_concurrent_migrate_db_runs_on_postgres`).

**Migrations are the only schema source (P0-M2).** The app no longer runs `create_all`. At startup,
`core/db_schema.assert_schema_at_head` refuses an empty, unversioned, behind-head or unknown-revision database with a
message naming the fix (`python -m scripts.migrate_db`) and a masked URL. The tests build every database from the
migrations: `tests/_db.py` upgrades a SQLite template once per session and copies it per test, so tests run on the
production schema at about the cost of `create_all`. `create_all` remains only in `scripts/migrate_db.py` (unversioned
legacy databases) and in migration tests that build such databases on purpose; `tests/test_startup_schema.py` fails if
it appears in app code.

## 2. Neo4j graph (planned, Vendor pack, ADR-0010)

```mermaid
flowchart LR
  V((Vendor)) -->|PROVIDES| S((Service))
  S -->|PROCESSES| D((DataType))
  V -->|USES| SP((Subprocessor))
  V -->|HOLDS| C((Certification))
  V -->|HAS_DOCUMENT| DOC((Document))
  C -->|EVIDENCED_BY| DOC
  SP -->|SAME_AS| V
  O((Org)) -->|ASSESSES| V
```

| Node | Key | Properties |
|---|---|---|
| `Org` | `org_id` | name |
| `Vendor` | `vendor_id` (= Postgres `vendors.id`) | name, risk_tier |
| `Service` | (`vendor_id`, name) | description |
| `DataType` | name (controlled list: PII, PHI, PCI, credentials, telemetry, …) | sensitivity |
| `Subprocessor` | normalised name | country |
| `Certification` | (`vendor_id`, type, issued) | type (SOC2 T2, ISO 27001, …), expires_on |
| `Document` | `document_id` (= Postgres) | kind, version |

Every edge carries `source_chunk_id` and `page` (provenance), plus `org_id`, so one org never sees another's graph.
Concentration risk query: `MATCH (o:Org {org_id:$o})-[:ASSESSES]->(v)-[:USES]->(sp) WITH sp, count(v) AS n WHERE n > 1 RETURN sp, n`.
Postgres stays the system of record; the graph can be rebuilt from `findings`/extraction results.

## 3. Redis (planned, ADR-0006)

| Key / stream | Type | TTL | Purpose |
|---|---|---|---|
| `nd:events:{alerts,tickets,approvals,vendor,audit}` | Stream, `MAXLEN ~ 10000` | trimmed | Event bus (ARCHITECTURE §7) |
| `nd:dlq` | Stream | trimmed, manual drain | Dead letters |
| `nd:ratelimit:{scope}:{key}` | String counter | window | slowapi storage (`core/ratelimit.py` already supports `RATE_LIMIT_STORAGE_URI`) |
| `nd:chaos:{visitor}` | String | per scenario cooldown | One incident at a time per visitor |
| `nd:llmcache:{sha256(model+prompt)}` | String | 24 h (config) | LiteLLM response cache |
| `nd:tokens:{org}:{yyyymmdd}` | Counter | 48 h | Daily token cap |
| `nd:lock:incident:{ci_id}` | String NX | run timeout | One active plan per CI |

Redis holds no data of record: losing it loses in-flight events only. Events are re-derivable from Postgres rows with a non-terminal status.

## 4. Retention and PII

| Data | Where | PII? | Retention | Rule |
|---|---|---|---|---|
| Password hash | `users.hashed_password` | secret | account life | bcrypt (`api/auth.py:93`) |
| OTP code | `users.otp` | secret | 10 min validity, 5 tries | Stored plain today; hash it (planned) |
| Ticket text | `tickets.raw_text` | yes | org-defined (planned default 365 d) | Redacted in audit (`services/audit_log.py:28`) |
| Screenshot | `tickets.raw_image_b64`, GCS | yes | 30 d (planned) | Move out of the DB row once GCS is required |
| SMTP user / password, Slack webhook URL | `org_configs.smtp_user`, `smtp_pass`, `slack_webhook_url` | secret | config life | Fernet-encrypted at rest (`EncryptedString`, P0-S1); key `NEURADESK_ENCRYPTION_KEY` from env (Secret Manager in Phase 2); write-only: never in an API response. SMTP columns are not yet used by code (mail uses `SMTP_*` env vars) |
| Session IP / UA | `user_sessions` | yes | until expiry + 30 d | Purge job (planned) |
| Audit entries | `services/audit.jsonl` → `audit_chain` | redacted | 1 year min (planned) | Hashed token, PII fields redacted (`services/audit_log.py:39-48`) |
| Public vendor uploads | `documents`, `chunks`, GCS | maybe | `retain_until` set at upload (period shown at sign-up) | Hard-delete job cascades to chunks + graph |
| LLM call records | `llm_calls` | no prompt text | 90 d (planned) | Token counts and cost only; prompts live in LangSmith |
| Admin feed | `admin_events` | ticket summaries | 7 d (planned) | Prune job |

## 5. Migration plan

### 5a. FAISS + `org_knowledge_docs` → `documents` / `chunks` (pgvector)

```mermaid
flowchart LR
  A[1 Alembic: CREATE EXTENSION vector,<br/>documents, chunks + HNSW + GIN tsv] --> B[2 PgVectorRetriever implements<br/>the existing search contract<br/>rag/retriever.py:126]
  B --> C[3 Backfill: rag/data/*.md + org_knowledge_docs<br/>→ documents/chunks, same chunker rag/loader.py:37]
  C --> D[4 Shadow mode: run both,<br/>log top-3 overlap]
  D --> E[5 Flag RETRIEVER_BACKEND=pgvector<br/>default; FAISS = offline fallback]
  E --> F[6 Admin KB upload writes documents/chunks;<br/>org_knowledge_docs read-only, dropped later]
```

- Lexical stage: **stays `rank-bm25`** by default. `content_tsv` + `ts_rank_cd` is built alongside it and becomes the default only if the P1-57 retrieval eval shows it's not worse (ADR-0003, conditional). The cross-encoder rerank stays the same, so the score thresholds (`core/config.py` `rag_score_threshold`, `rag_verify_floor`) keep their meaning.
- Gate: `tests/test_retriever.py` passes against both backends; `tests/eval_kb_coverage.py` shows no regression.

### 5b. `services/audit.jsonl` → `audit_chain`

1. Create `audit_chain` with a trigger that blocks `UPDATE`/`DELETE` (append-only).
2. `core.audit.append()` computes `row_hash = sha256(prev_hash || canonical_json(row))` in one transaction, taking an advisory lock.
3. Backfill: read the rotated `audit.jsonl*` files oldest first, append rows with `actor_type='system'` and `payload_redacted` as-is (they're already redacted).
4. Dual-write for one release; then the JSON-lines handler is removed.
5. `verify` command recomputes the chain; CI runs it against a seeded DB.

The local `services/audit.jsonl` is runtime output and isn't tracked in git (`.gitignore`), so the backfill only applies to deployed environments.
