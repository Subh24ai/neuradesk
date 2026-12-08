# Build arguments shared by stages (P0-C9). Override with --build-arg.
ARG TORCH_VERSION=2.12.0
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

# ── Stage 0: frontend ─────────────────────────────────────────────────────────
# Builds the React SPA. frontend/dist is excluded from the build context
# (.dockerignore), so it must be built here or the image ships without the UI.
FROM node:20-alpine AS frontend

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ── Stage 1a: CPU-only PyTorch (P0-C9) ────────────────────────────────────────
# sentence-transformers needs torch. From PyPI, torch on linux pulls ~2.3–2.6 GB of
# NVIDIA CUDA wheels the app never uses (it runs on CPU). Install the CPU build
# from the PyTorch index first, in its own layer: it stays cached until
# TORCH_VERSION changes. The CPU index has wheels for linux/amd64 and linux/arm64.
# Bump TORCH_VERSION together with the torch in the dev venv
# (tests/test_dockerfile.py checks they match).
FROM python:3.11-slim AS torch-cpu

ARG TORCH_VERSION
ARG TORCH_INDEX_URL

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

# The BuildKit cache mount keeps downloaded wheels on the build host between
# builds (never in an image layer), so a rebuild after a pyproject.toml change
# doesn't download everything again. CI runners start empty (INFRA.md §1).
RUN --mount=type=cache,id=pip,target=/root/.cache/pip,sharing=locked \
    pip install --upgrade pip \
    && pip install --prefix=/install \
        --index-url "${TORCH_INDEX_URL}" "torch==${TORCH_VERSION}" \
    && echo "torch==${TORCH_VERSION}" > /tmp/torch-constraint.txt

# ── Stage 1b: builder ─────────────────────────────────────────────────────────
# Installs the remaining Python dependencies into /install so the runtime image
# can copy them without needing build tools.
FROM torch-cpu AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
# Non-editable install: all deps land in /install; source is copied in the runtime stage.
# PYTHONPATH=/app (set in runtime) resolves app packages from /app at runtime.
# PYTHONPATH makes pip see the CPU torch already in /install, so it isn't fetched
# again; the constraint makes the build fail instead of swapping in the CUDA build.
# TODO(P0-C10): runtime image without the [dev] extras.
RUN --mount=type=cache,id=pip,target=/root/.cache/pip,sharing=locked \
    PYTHONPATH=/install/lib/python3.11/site-packages \
        pip install --prefix=/install \
        -c /tmp/torch-constraint.txt ".[dev]"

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

# Migrate to Alembic head, then run CMD (P0-M2). MIGRATE_ON_START=false skips the
# migration when a separate step already ran it (compose `migrate`, Helm Job).
ENTRYPOINT ["sh", "/app/infra/docker-entrypoint.sh"]
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
