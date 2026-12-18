#!/bin/sh
# Fails if the API image holds an ML or LLM library, or can't load the app [P1].
# Usage: sh scripts/check_api_image.sh <image>
set -e
docker run --rm -i --entrypoint python -e API_SECRET_KEY=image-check-image-check-image-check \
    -e DATABASE_URL=postgresql://nobody@localhost/none "$1" - <<'PY'
import importlib.metadata as metadata
import sys

BANNED = ("torch", "faiss", "sentence-transformers", "transformers", "numpy", "dspy", "langgraph", "langchain",
          "langsmith", "litellm", "openai", "anthropic", "groq", "nvidia", "scipy", "scikit-learn", "pytest", "mypy")
installed = sorted(d.metadata["Name"].lower() for d in metadata.distributions())
found = [name for name in installed if name.startswith(BANNED)]
import api.main  # noqa: E402

print(f"{len(installed)} packages; app loads with {len(api.main.app.routes)} routes; ML or LLM libraries: {found or 'none'}")
sys.exit(1 if found else 0)
PY
