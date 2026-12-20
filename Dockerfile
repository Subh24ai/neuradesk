# ── Stage 0: frontend ─────────────────────────────────────────────────────────
# Builds the React SPA. frontend/dist is excluded from the build context
# (.dockerignore), so it must be built here or the image ships without the UI.
FROM node:20-alpine AS frontend

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ── Stage 1: builder ──────────────────────────────────────────────────────────
# Installs all Python dependencies into /install so the runtime image
# can copy them without needing build tools.
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
# Non-editable install: all deps land in /install; source is copied in the runtime stage.
# PYTHONPATH=/app (set in runtime) resolves app packages from /app at runtime.
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --prefix=/install ".[dev]"

# ── Stage 2: runtime ──────────────────────────────────────────────────────────
# Lean image: no build tools, non-root user, source copied last.
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    HOME=/tmp

# Runtime system libs only (libpq for psycopg2)
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /install /usr/local

WORKDIR /app

# Non-root user — principle of least privilege
RUN groupadd --gid 1000 appgroup \
    && useradd --uid 1000 --gid appgroup --no-create-home appuser \
    && chown appuser:appgroup /app
# /app itself must be writable: with no DATABASE_URL the app creates its SQLite
# file here, and the FAISS index + reload sentinel are written to the working dir.
# (COPY --chown only owns the copied files, not the WORKDIR, which root creates.)

# Copy source (invalidates only this layer on code changes)
COPY --chown=appuser:appgroup . .
# Built SPA from stage 0 — FastAPI serves it from /app/frontend/dist.
COPY --from=frontend --chown=appuser:appgroup /frontend/dist ./frontend/dist

USER appuser

EXPOSE 8000

# An open admin dashboard keeps its live connection for ever: without the time limit the
# server would wait for it on every deployment until the host kills it, tickets included.
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]
