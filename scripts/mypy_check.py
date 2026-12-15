"""Type-check each package and compare with the baseline of known errors [P8].

Usage (from the repo root)::

    python -m scripts.mypy_check            # fails on a new error, or on one that was fixed but is still listed
    python -m scripts.mypy_check --shrink   # removes fixed errors from mypy-baseline.txt; never adds any

v1 code had errors when strict checking started; they are listed in
``mypy-baseline.txt``. The list may only get shorter. Line numbers are left out,
so moving code around doesn't count as a new error.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
BASELINE: Path = REPO_ROOT / "mypy-baseline.txt"

# Checked one at a time. tests/test_ci_config.py fails if a package is missing here.
PACKAGES: tuple[str, ...] = (
    "agents", "api", "audit", "core", "dspy_modules", "events", "mcp_server.py", "notifications",
    "rag", "scripts", "services", "storage", "tracing", "worker",
)

_ERROR = re.compile(r"^(?P<path>[^:]+):\d+(?::\d+)?: error: (?P<message>.+)$")


def parse_errors(output: str) -> Counter[str]:
    """Return mypy's errors as ``path: message``, without line numbers."""
    found = (_ERROR.match(line) for line in output.splitlines())
    return Counter(f"{m['path']}: {m['message']}" for m in found if m)


def read_baseline(text: str) -> Counter[str]:
    """Return the known errors listed in a baseline file's text."""
    return Counter(line for line in text.splitlines() if line and not line.startswith("#"))


def shrink(known: Counter[str], found: Counter[str]) -> Counter[str]:
    """Return the known errors that still exist. Never contains an error that wasn't known."""
    return known & found


def run_mypy(package: str) -> Counter[str]:
    """Return one package's errors; exits if mypy itself failed, so a crash can't pass as clean."""
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--follow-imports=silent", "--no-error-summary", "--no-pretty", package],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=600,
    )
    errors = parse_errors(result.stdout)
    if result.returncode not in (0, 1) or (result.returncode == 1 and not errors):
        sys.exit(f"mypy could not check {package}:\n{result.stdout}{result.stderr}")
    return errors


def _write(errors: Counter[str]) -> None:
    """Write the baseline file."""
    header = "# Known mypy errors. May only shrink: python -m scripts.mypy_check --shrink\n"
    BASELINE.write_text(header + "".join(f"{e}\n" for e in sorted(errors.elements())))


def main(argv: list[str]) -> int:
    """Check every package; return 0 only when the errors equal the baseline."""
    known = read_baseline(BASELINE.read_text())
    found: Counter[str] = Counter()
    for package in PACKAGES:
        errors = run_mypy(package)
        print(f"{package}: {errors.total()} known or new errors")
        found += errors

    new, fixed = found - known, known - found
    if new:
        print("\nNew type errors:\n  " + "\n  ".join(sorted(new.elements())), file=sys.stderr)
    if fixed and "--shrink" in argv:
        _write(shrink(known, found))
        print(f"\nRemoved {fixed.total()} fixed errors from {BASELINE.name}")
        fixed.clear()
    if fixed:
        print("\nFixed but still listed (run: python -m scripts.mypy_check --shrink):\n  "
              + "\n  ".join(sorted(fixed.elements())), file=sys.stderr)
    return 1 if new or fixed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
