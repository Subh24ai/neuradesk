# 0006. Redis Streams for the event bus
- Status: Accepted
- Date: 2026-12-08

## Context
Today the worker polls Postgres for `pending` tickets (`api/main.py:192`) and recovers stale ones
(`api/main.py:109`, `:150`). Alerts, approvals and vendor jobs need the same "nothing runs inside the
HTTP request" pattern (V2_DESIGN.md §3 step 2) with retries and a dead-letter.

## Decision
- Redis Streams, one stream per domain event family (`nd:events:alerts|tickets|approvals|vendor|audit`), consumer groups per worker role, and a single `nd:dlq`.
- Envelope, retry/backoff, idempotency and DLQ rules are as in ARCHITECTURE.md §7.
- Postgres stays the source of truth. A reconciler re-enqueues rows stuck in a non-terminal status, so Redis data loss is recoverable.
- The same Redis serves the cache, rate limits (`core/ratelimit.py` storage URI) and locks.

## Consequences
- Adds Redis to docker-compose and Helm.
- At-least-once delivery means every consumer must be idempotent (the `processed_events` table).

## Alternatives considered
- **Keep DB polling.** Rejected: poll latency, no consumer groups, and it doesn't scale to several event types.
- **GCP Pub/Sub.** Rejected: ties local dev to the cloud and has no replay from offset locally.
- **Kafka / Redpanda.** Rejected: too heavy for one VM.
- **Celery / RQ.** Rejected: task queues, not an event log; no fan-out to several consumer groups.
