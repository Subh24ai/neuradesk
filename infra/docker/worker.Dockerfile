# The worker: takes tickets from the queue and runs the agents [P1, P2]. Serves only GET /health.
# Build from the repo root: docker build -f infra/docker/worker.Dockerfile -t neuradesk-worker .

FROM python:3.11-slim AS packages
WORKDIR /build
COPY requirements/worker.lock requirements/
COPY vendor/wheels vendor/wheels
# The second index has the CPU build of torch; the default one brings several GB of GPU libraries.
RUN pip install --no-cache-dir --prefix=/install --require-hashes --only-binary :all: \
    --extra-index-url https://download.pytorch.org/whl/cpu -r requirements/worker.lock

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app HOME=/tmp HF_HOME=/models
RUN groupadd --gid 1000 appgroup && useradd --uid 1000 --gid appgroup --no-create-home appuser
COPY --from=packages /install /usr/local
# The embedding and reranking models are part of the image, so a new worker doesn't download them.
# The names must match embed_model and cross_encoder_model in core/config.py (tests/test_ci_config.py).
RUN python -c "from sentence_transformers import CrossEncoder, SentenceTransformer; \
SentenceTransformer('all-MiniLM-L6-v2'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')" \
    && chmod -R a+rX /models
ENV HF_HUB_OFFLINE=1
WORKDIR /app
# /app itself must be writable: the search index and its reload marker are saved there.
RUN chown appuser:appgroup /app
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup alembic ./alembic
COPY --chown=appuser:appgroup agents ./agents
COPY --chown=appuser:appgroup audit ./audit
COPY --chown=appuser:appgroup core ./core
COPY --chown=appuser:appgroup dspy_modules ./dspy_modules
COPY --chown=appuser:appgroup events ./events
COPY --chown=appuser:appgroup notifications ./notifications
COPY --chown=appuser:appgroup rag ./rag
COPY --chown=appuser:appgroup tracing ./tracing
COPY --chown=appuser:appgroup worker ./worker
USER appuser
EXPOSE 8080
# No migration step: the worker refuses to start until the API's image or a release job has migrated.
CMD ["python", "-m", "worker"]
