# NeuraDesk developer commands. CI uses the same targets with PY=python.
PY ?= .venv/bin/python
COMPOSE ?= docker compose
# With another PY (CI), the virtual environment is not needed.
VENV := $(filter .venv/bin/python,$(PY))

.PHONY: dev down test db-test lint typecheck frontend check migrate lock install

.env:
	cp .env.example .env
	@echo "Created .env from .env.example. Add GROQ_API_KEY to it for real triage."

# Only when there is no virtual environment yet; an existing one is never changed.
.venv/bin/python:
	python3.11 -m venv .venv
	$(MAKE) install PY=.venv/bin/python

# Exactly the locked versions, each checked against its hash.
install:
	$(PY) -m pip install --require-hashes --only-binary :all: \
		--extra-index-url https://download.pytorch.org/whl/cpu -r requirements/dev.lock

# After changing dependencies in pyproject.toml. Needs uv (https://docs.astral.sh/uv). Keeps every version
# that still fits; to move one, run it with UV_ARGS="--upgrade-package <name>".
UV ?= uv
lock:
	$(foreach g,api worker dev,$(UV) pip compile -q pyproject.toml --universal --python-version 3.11 \
		--generate-hashes --custom-compile-command "make lock" $(if $(filter api,$(g)),,--extra $(g)) \
		$(UV_ARGS) -o requirements/$(g).lock &&) true

# npm writes this file last. The folder alone proves nothing: docker-compose creates it empty.
NODE_STAMP := frontend/node_modules/.package-lock.json

$(NODE_STAMP): frontend/package-lock.json
	cd frontend && npm ci --no-audit --no-fund
	@touch $(NODE_STAMP)

# Postgres, Redis, migrations, API, worker, mock enterprise API, frontend (http://localhost:3000)
dev: .env
	$(COMPOSE) --profile frontend up -d --build --wait

down:
	$(COMPOSE) --profile frontend --profile test down

# Throwaway Postgres (5433) and Redis (6380) for the tests.
db-test: .env
	$(COMPOSE) --profile test up -d --wait db-test redis-test

test: $(VENV) db-test
	$(PY) -m pytest tests/ -v --tb=short

lint: $(VENV)
	$(PY) -m ruff check .

typecheck: $(VENV)
	$(PY) -m scripts.mypy_check

frontend: $(NODE_STAMP)
	cd frontend && npm run build

check: lint typecheck test frontend

migrate: $(VENV)
	$(PY) -m scripts.migrate_db
