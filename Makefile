# NeuraDesk developer commands. CI uses the same targets with PY=python.
PY ?= .venv/bin/python
COMPOSE ?= docker compose
# With another PY (CI), the virtual environment is not needed.
VENV := $(filter .venv/bin/python,$(PY))

.PHONY: dev down test db-test lint typecheck frontend check migrate

.env:
	cp .env.example .env
	@echo "Created .env from .env.example. Add GROQ_API_KEY to it for real triage."

# Only when there is no virtual environment yet; an existing one is never changed.
.venv/bin/python:
	python3.11 -m venv .venv
	.venv/bin/pip install -e ".[dev]"

frontend/node_modules: frontend/package-lock.json
	cd frontend && npm ci --no-audit --no-fund
	@touch frontend/node_modules

# Postgres, Redis, migrations, API, mock enterprise API, frontend (http://localhost:3000)
dev: .env
	$(COMPOSE) --profile frontend up -d --build --wait

down:
	$(COMPOSE) --profile frontend --profile test down

db-test: .env
	$(COMPOSE) up -d --wait db-test

test: $(VENV) db-test
	$(PY) -m pytest tests/ -v --tb=short

lint: $(VENV)
	$(PY) -m ruff check .

typecheck: $(VENV)
	$(PY) -m scripts.mypy_check

frontend: frontend/node_modules
	cd frontend && npm run build

check: lint typecheck test frontend

migrate: $(VENV)
	$(PY) -m scripts.migrate_db
