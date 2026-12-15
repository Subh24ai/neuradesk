# The API: auth, REST, WebSockets and the built web app. No agents, models or LLM libraries [P1].
# Build from the repo root: docker build -f infra/docker/api.Dockerfile -t neuradesk-api .

# ── Web app ───────────────────────────────────────────────────────────────────
# frontend/dist is excluded from the build context (.dockerignore), so it is built here.
FROM node:20-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ── Python packages ───────────────────────────────────────────────────────────
FROM python:3.11-slim AS packages
WORKDIR /build
# The base dependencies only: the ML stack is in worker.lock, test tools are in dev.lock.
COPY requirements/api.lock requirements/
RUN pip install --no-cache-dir --prefix=/install --require-hashes --only-binary :all: -r requirements/api.lock

# ── Runtime ───────────────────────────────────────────────────────────────────
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app HOME=/tmp
RUN groupadd --gid 1000 appgroup && useradd --uid 1000 --gid appgroup --no-create-home appuser
COPY --from=packages /install /usr/local
WORKDIR /app
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup alembic ./alembic
COPY --chown=appuser:appgroup api ./api
COPY --chown=appuser:appgroup audit ./audit
COPY --chown=appuser:appgroup core ./core
COPY --chown=appuser:appgroup events ./events
COPY --chown=appuser:appgroup notifications ./notifications
COPY --chown=appuser:appgroup scripts ./scripts
COPY --chown=appuser:appgroup storage ./storage
COPY --chown=appuser:appgroup infra/docker-entrypoint.sh ./infra/docker-entrypoint.sh
COPY --from=frontend --chown=appuser:appgroup /frontend/dist ./frontend/dist
USER appuser
EXPOSE 8000
# Bring the schema to head, then run CMD. The server never starts if migration fails.
ENTRYPOINT ["sh", "/app/infra/docker-entrypoint.sh"]
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
