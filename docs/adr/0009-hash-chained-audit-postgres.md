# 0009. Hash-chained audit table in Postgres
- Status: Accepted
- Date: 2026-12-08

## Context
`services/audit_log.py` writes one JSON line per enterprise call to a rotating local file, with PII
fields redacted (`services/audit_log.py:28`) and the bearer token hashed (`services/audit_log.py:46`).
It isn't tamper-evident, isn't shared across workers or pods, and isn't viewable in the UI.
V2_DESIGN.md §6 wants an append-only table, each row hashed with the previous row's hash, viewable in the UI.

## Decision
- `audit_chain` table (DATA_MODEL.md §1b). `row_hash = sha256(prev_hash || canonical_json(fields))`; `seq` is assigned under a transaction-scoped advisory lock.
- A DB trigger rejects UPDATE/DELETE; the app role has INSERT/SELECT only.
- Redaction rules move from `services/audit_log.py` into `core.audit` unchanged.
- A `verify` command recomputes the chain. The latest hash is exported daily to a separate store (GCS object with retention lock, planned) so a rewrite of the whole table is detectable.
- Every approval, plan-step execution, change record, policy denial and admin role change is audited.

## Consequences
- Writes are serialised per chain. Fine at demo scale; partition by org if needed.
- Backfill from `audit.jsonl` (DATA_MODEL.md §5b).

## Alternatives considered
- **Keep JSON-lines.** Rejected: per-pod files, not tamper-evident.
- **immudb / ledger DB.** Rejected: another service.
- **Cloud Audit Logs.** Rejected: covers GCP API calls, not app-level decisions.
