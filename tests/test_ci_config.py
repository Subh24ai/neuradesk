"""CI, the Makefile and docker-compose run the checks B1 promises [P7, P8]."""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import mypy_check

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
# Errors in v1 code when strict checking started. Only used until mainV2 has a baseline to compare with.
_FIRST_BASELINE: int = 88


def _yaml(path: str) -> dict[Any, Any]:
    """Load a YAML file from the repo."""
    return yaml.safe_load((_REPO_ROOT / path).read_text())


def _commands(job: dict[str, Any]) -> str:
    """Return every command a CI job runs, as one text."""
    return "\n".join(step.get("run", "") for step in job["steps"])


def _base_baseline() -> Counter[str] | None:
    """Return mainV2's baseline, or None while mainV2 has none (or isn't fetched)."""
    for ref in ("origin/mainV2", "mainV2"):
        shown = subprocess.run(["git", "show", f"{ref}:{mypy_check.BASELINE.name}"], cwd=_REPO_ROOT,
                               capture_output=True, text=True)
        if shown.returncode == 0:
            return mypy_check.read_baseline(shown.stdout)
    return None


def test_mypy_baseline_only_shrinks() -> None:
    """No error was added to the list, compared with mainV2."""
    current = mypy_check.read_baseline(mypy_check.BASELINE.read_text())
    base = _base_baseline()
    if base is None:
        assert current.total() <= _FIRST_BASELINE
    else:
        assert current - base == Counter()


def test_shrink_never_adds_an_error() -> None:
    """--shrink drops fixed errors and ignores new ones."""
    known = Counter({"a.py: old": 2, "a.py: fixed": 1})
    assert mypy_check.shrink(known, Counter({"a.py: old": 1, "b.py: new": 3})) == Counter({"a.py: old": 1})


@pytest.mark.parametrize("found, code", [
    ({"a.py: old": 1}, 0),
    ({"a.py: old": 2}, 1),  # the same error again is a new one
    ({"a.py: old": 1, "a.py: new": 1}, 1),
    ({}, 1),  # fixed, so the list must shrink
])
def test_mypy_check_fails_on_new_and_on_stale_errors(
    found: dict[str, int], code: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Only an exact match with the baseline passes."""
    baseline = tmp_path / "mypy-baseline.txt"
    baseline.write_text("# header\na.py: old\n")
    monkeypatch.setattr(mypy_check, "BASELINE", baseline)
    monkeypatch.setattr(mypy_check, "PACKAGES", ("a.py",))
    monkeypatch.setattr(mypy_check, "run_mypy", lambda package: Counter(found))
    assert mypy_check.main([]) == code


def test_error_lines_lose_their_line_numbers() -> None:
    """Moving code doesn't create a new error."""
    out = 'api/a.py:10: error: Bad thing  [arg-type]\napi/a.py:99:4: error: Bad thing  [arg-type]\nnote\n'
    assert mypy_check.parse_errors(out) == Counter({"api/a.py: Bad thing  [arg-type]": 2})


def test_mypy_checks_every_package() -> None:
    """A new package can't skip type checking."""
    from tests.test_layering import _ALLOWED

    assert {p.removesuffix(".py") for p in mypy_check.PACKAGES} == set(_ALLOWED)


def test_ci_has_postgres_and_frontend_jobs() -> None:
    """CI runs the suite on Postgres, checks types and lint, and builds the frontend."""
    jobs = _yaml(".github/workflows/ci.yml")["jobs"]
    assert jobs["test"]["services"]["postgres"]["image"].startswith("postgres:16")
    assert jobs["test"]["services"]["redis"]["image"].startswith("redis:7")
    python = _commands(jobs["test"])
    for needed in ("make lint", "make typecheck", "pytest tests/"):
        assert needed in python
    frontend = _commands(jobs["frontend"])
    assert "npm ci" in frontend and "npm run build" in frontend


def test_ci_runs_for_pull_requests_into_mainv2() -> None:
    """mainV2 is the base branch; main is frozen. (YAML reads the key ``on`` as True.)"""
    assert _yaml(".github/workflows/ci.yml")[True]["pull_request"]["branches"] == ["mainV2"]


def test_make_check_runs_every_check() -> None:
    """`make check` is lint, types, tests on Postgres and the frontend."""
    makefile = (_REPO_ROOT / "Makefile").read_text()
    deps = re.search(r"^check:(.*)$", makefile, re.MULTILINE)
    assert deps and {"lint", "typecheck", "test", "frontend"} <= set(deps[1].split())
    for target in ("dev", "test", "lint", "check", "migrate"):
        assert re.search(rf"^{target}:", makefile, re.MULTILINE), f"make {target} is missing"


def test_make_frontend_installs_into_an_empty_node_modules(tmp_path: Path) -> None:
    """docker-compose leaves an empty frontend/node_modules; make must still install the packages."""
    (tmp_path / "frontend" / "node_modules").mkdir(parents=True)
    (tmp_path / "frontend" / "package-lock.json").write_text("{}")
    os.utime(tmp_path / "frontend" / "package-lock.json", (0, 0))  # older than the empty folder
    plan = subprocess.run(["make", "-n", "-f", str(_REPO_ROOT / "Makefile"), "frontend"], cwd=tmp_path,
                          capture_output=True, text=True, check=True)
    assert "npm ci" in plan.stdout


def test_compose_has_the_local_stack() -> None:
    """Postgres, Redis and the app run locally; tests use their own database server."""
    services = _yaml("docker-compose.yml")["services"]
    assert {"db", "db-test", "redis", "redis-test", "migrate", "backend", "worker", "enterprise-api", "frontend"} <= set(services)
    assert services["db-test"]["tmpfs"] and services["db-test"]["profiles"] == ["test"]
    assert services["redis-test"]["profiles"] == ["test"]
    assert "DATABASE_URL" not in services["db-test"].get("environment", {})


def test_every_image_is_built_from_the_one_dockerfile() -> None:
    """There is a single Dockerfile, and everything that names one points at it."""
    tracked = subprocess.run(["git", "ls-files", "*Dockerfile*"], cwd=_REPO_ROOT, capture_output=True, text=True)
    assert tracked.stdout.split() == ["infra/Dockerfile"]
    services = _yaml("docker-compose.yml")["services"].values()
    assert {s["build"]["dockerfile"] for s in services if "build" in s} == {"infra/Dockerfile"}
