"""Which package may import which (ARCHITECTURE §4, RC-02).

``_ALLOWED`` is the rule for the packages that exist today; a new package must be added.
``_KNOWN_INVERSIONS`` lists the v1 imports that break it. That list may only get shorter: a new
inversion fails, and so does an entry whose import is gone.
"""

from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent

# v1 names stand for their v2 layer: rag = knowledge, notifications = connectors, dspy_modules = llm,
# services and mcp_server.py = mcp_servers. tracing and storage are helpers on the core side.
_ALLOWED: dict[str, set[str]] = {
    "api": {"notifications", "rag", "storage", "tracing", "core"},
    "agents": {"dspy_modules", "notifications", "rag", "tracing", "core"},
    "dspy_modules": {"core"},
    "notifications": {"core"},
    "rag": {"core"},
    "services": {"core"},
    "mcp_server": {"core"},
    "storage": {"core"},
    "tracing": {"core"},
    "scripts": {"api", "core"},  # command-line entry points
    "core": set(),
}

_KNOWN_INVERSIONS: set[tuple[str, str]] = {
    ("agents/escalation_node.py", "api"),
    ("agents/executions.py", "api"),
    ("agents/targets.py", "api"),
    ("api/a2a.py", "agents"),
    ("api/main.py", "agents"),
    ("mcp_server.py", "api"),
    ("mcp_server.py", "dspy_modules"),
    ("mcp_server.py", "rag"),
    ("notifications/slack.py", "api"),
    ("rag/retriever.py", "agents"),
}


def _source_files() -> dict[str, list[Path]]:
    """Return every top-level package (or module) with its Python files."""
    found: dict[str, list[Path]] = {}
    for entry in _REPO_ROOT.iterdir():
        if entry.name.startswith(".") or entry.name in {"tests", "alembic", "frontend", "docs", "venv", "env"}:
            continue
        files = [entry] if entry.suffix == ".py" else sorted(entry.rglob("*.py")) if entry.is_dir() else []
        if files:
            found[entry.stem] = files
    return found


def _imported_packages(path: Path) -> set[str]:
    """Return the top-level names a file imports, inside functions too."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def _inversions() -> set[tuple[str, str]]:
    """Return every (file, imported package) that the rule forbids."""
    return {
        (str(path.relative_to(_REPO_ROOT)), target)
        for package, files in _source_files().items() for path in files
        for target in (_imported_packages(path) & set(_ALLOWED)) - {package} - _ALLOWED.get(package, set())
    }


def test_every_package_has_a_rule() -> None:
    """A new package can't skip the import rule."""
    assert set(_source_files()) == set(_ALLOWED)


def test_no_new_layering_inversions() -> None:
    """Nothing new breaks the import rule."""
    assert _inversions() - _KNOWN_INVERSIONS == set()


def test_fixed_inversions_leave_the_list() -> None:
    """The list of known inversions only shrinks."""
    assert _KNOWN_INVERSIONS - _inversions() == set()
