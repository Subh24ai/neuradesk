#!/bin/sh
# Image entrypoint (P0-M2): bring the schema to Alembic head, then run the command.
#
# The app never creates tables and refuses to start unless the database is at head,
# so a plain `docker run <image>` migrates first. Set MIGRATE_ON_START=false when
# something else migrates before the app starts:
#   - docker-compose: the one-shot `migrate` service (the backend waits for it)
#   - Phase 2 Helm: a pre-upgrade Job (INFRA.md §5)
#   - containers that don't use the database (the mock enterprise API)
# Parallel runs are safe on Postgres: scripts/migrate_db.py holds an advisory lock.
set -e

if [ "${MIGRATE_ON_START:-true}" != "false" ]; then
    echo "entrypoint: running database migrations (python -m scripts.migrate_db)"
    python -m scripts.migrate_db
else
    echo "entrypoint: MIGRATE_ON_START=false, skipping migrations"
fi

exec "$@"
