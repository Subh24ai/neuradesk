"""Images and CI install exact versions, each checked by hash, and litellm from the vendored wheel [P8]."""

from __future__ import annotations

import hashlib
import re
import tomllib
import zipfile
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement

_ROOT: Path = Path(__file__).resolve().parent.parent
_WHEEL: Path = _ROOT / "vendor" / "wheels" / "litellm-1.49.1-py3-none-any.whl"
_LOCKS: tuple[str, ...] = ("api", "worker", "dev")
# Malicious releases (March and October 2026).
_NEVER: set[tuple[str, str]] = {("litellm", "1.82.7"), ("litellm", "1.82.8"), ("litellm", "1.107.0")}


def _name(text: str) -> str:
    """Return a package name in its normal form."""
    return re.sub(r"[-_.]+", "-", text).lower()


def _entries(lock: str) -> list[str]:
    """Return a lock file's requirements, one text each, hashes included."""
    text = re.sub(r"^\s*#.*\n", "", (_ROOT / "requirements" / f"{lock}.lock").read_text(), flags=re.MULTILINE)
    return [entry for entry in re.split(r"\n(?=\S)", text.strip()) if entry]


def _versions(lock: str) -> dict[str, set[str]]:
    """Return every locked version by package. torch has one per platform."""
    found: dict[str, set[str]] = {}
    for entry in _entries(lock):
        if entry.startswith("vendor/wheels/"):
            name, version = entry.removeprefix("vendor/wheels/").split("-")[:2]
        else:
            name, version = entry.split()[0].split("==")
        found.setdefault(_name(name.split("[")[0]), set()).add(version)
    return found


@pytest.mark.parametrize("lock", _LOCKS)
def test_every_locked_package_has_a_hash(lock: str) -> None:
    """One exact version, or a vendored file, and at least one hash."""
    entries = _entries(lock)
    assert len(entries) > 50
    for entry in entries:
        assert "--hash=sha256:" in entry, entry
        assert re.match(r"[\w.\-\[\],]+==\S+|vendor/wheels/\S+\.whl", entry), entry
        assert "://" not in entry, entry


@pytest.mark.parametrize("lock", _LOCKS)
def test_locks_match_pyproject(lock: str) -> None:
    """Someone who changes a dependency must run `make lock`."""
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]
    extras = project["optional-dependencies"]
    wanted = {"api": [], "worker": extras["worker"], "dev": extras["worker"] + extras["dev"]}[lock]
    locked = _versions(lock)
    for requirement in map(Requirement, project["dependencies"] + wanted):
        if requirement.name != "neuradesk":
            assert all(v in requirement.specifier for v in locked[_name(requirement.name)]), str(requirement)


def test_the_tests_run_on_what_ships() -> None:
    """The images hold the same versions as the environment the tests run in."""
    dev = _versions("dev")
    for lock in ("api", "worker"):
        assert {name: v for name, v in _versions(lock).items() if dev.get(name) != v} == {}


@pytest.mark.parametrize("lock", _LOCKS)
def test_no_malicious_release(lock: str) -> None:
    """The compromised litellm releases can't come back through a lock file."""
    assert not {(name, v) for name, versions in _versions(lock).items() for v in versions} & _NEVER


def test_litellm_is_the_vendored_wheel() -> None:
    """The committed file, its README and both lock files agree, and it holds no commercially licensed code."""
    digest = hashlib.sha256(_WHEEL.read_bytes()).hexdigest()
    assert digest in (_WHEEL.parent / "README.md").read_text()
    for lock in ("worker", "dev"):
        [entry] = [e for e in _entries(lock) if "litellm" in e.split()[0]]
        assert entry.startswith(f"vendor/wheels/{_WHEEL.name} ") and re.findall(r"sha256:(\w+)", entry) == [digest]
    assert "litellm" not in _versions("api")
    files = zipfile.ZipFile(_WHEEL).namelist()
    assert {f.split("/")[0] for f in files} == {"litellm", "litellm-1.49.1.dist-info", "requirements.txt"}


def test_every_install_checks_hashes() -> None:
    """Docker, CI and `make install`: pip only ever installs from a lock file, and never builds from source."""
    places = {
        "infra/docker/api.Dockerfile": "requirements/api.lock",
        "infra/docker/worker.Dockerfile": "requirements/worker.lock",
        "Makefile": "requirements/dev.lock",
    }
    for path, lock in places.items():
        text = re.sub(r"\\\n\s*", "", (_ROOT / path).read_text())
        [install] = re.findall(r"pip install .*", text)
        assert "--require-hashes" in install and "--only-binary :all:" in install and install.endswith(f"-r {lock}")
    jobs = yaml.safe_load((_ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    commands = {name: "\n".join(s.get("run", "") for s in job["steps"]) for name, job in jobs.items()}
    assert "make install" in commands["test"]
    assert "pip install" not in "\n".join(commands.values())
    assert "scripts/check_worker_image.sh" in commands["worker-image"]
