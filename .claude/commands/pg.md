---
description: Postgres test DB is up; run Postgres tests + full suite
---
pg-test is running: TEST_POSTGRES_URL=postgresql://postgres:test@localhost:5433/postgres
It is a throwaway postgres:16 container. Its public schema may be dropped. Never use port 5432.

Run the Postgres-specific tests for the current task, the full suite with TEST_POSTGRES_URL set,
and (if migrations changed) the CLI round trip: upgrade head → downgrade base → upgrade head.
Fix anything that fails. Report counts, then tell me I can run `docker stop pg-test`.
Continue with the current step afterwards (stop where /go or /wrap says to stop).
