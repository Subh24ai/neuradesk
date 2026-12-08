"""The image installs CPU-only PyTorch, pinned, before the project's dependencies (P0-C9).

On linux, ``sentence-transformers`` pulls torch from PyPI together with about
2.3–2.6 GB of NVIDIA CUDA wheels the app never uses (it runs on CPU). The
Dockerfile installs torch from the PyTorch CPU index in its own stage, and the
project install must see that torch and never replace it.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests._db import REPO_ROOT

DOCKERFILE: str = (REPO_ROOT / "infra" / "Dockerfile").read_text()
CPU_INDEX: str = "https://download.pytorch.org/whl/cpu"


def _stage(name: str) -> str:
    """Return the text of the Dockerfile stage ``name`` (up to the next FROM)."""
    match = re.search(rf"^FROM [^\n]+ AS {name}\n(.*?)(?=^FROM |\Z)", DOCKERFILE, re.M | re.S)
    assert match, f"stage {name!r} not found"
    return match.group(1)


def _arg(name: str) -> str:
    """Return the default value of ``ARG name=value``."""
    match = re.search(rf"^ARG {name}=(\S+)$", DOCKERFILE, re.M)
    assert match, f"ARG {name} with a default not found"
    return match.group(1)


def test_torch_comes_from_the_cpu_index_pinned() -> None:
    """A torch-cpu stage installs torch==TORCH_VERSION from the CPU index only."""
    stage = _stage("torch-cpu")
    assert _arg("TORCH_INDEX_URL") == CPU_INDEX
    assert re.fullmatch(r"\d+\.\d+\.\d+", _arg("TORCH_VERSION"))
    assert '--index-url "${TORCH_INDEX_URL}"' in stage
    assert '"torch==${TORCH_VERSION}"' in stage
    assert "--prefix=/install" in stage


def test_builder_builds_on_torch_stage_and_keeps_its_torch() -> None:
    """The project install sees the CPU torch (PYTHONPATH) and is constrained to it."""
    assert re.search(r"^FROM torch-cpu AS builder$", DOCKERFILE, re.M)
    builder = _stage("builder")
    assert "PYTHONPATH=/install/lib/python3.11/site-packages" in builder
    assert re.search(r"-c /tmp/torch-constraint\.txt", builder)
    assert 'torch==${TORCH_VERSION}' in _stage("torch-cpu") + builder
    assert "download.pytorch.org" not in builder, "only torch may come from the PyTorch index"


def test_torch_pin_matches_the_test_environment() -> None:
    """The image runs the torch version the test suite runs (bump both together)."""
    import torch

    assert torch.__version__.split("+")[0] == _arg("TORCH_VERSION")


def test_python_minor_version_matches_site_packages_path() -> None:
    """The PYTHONPATH trick hard-codes python3.11; the base images must be 3.11."""
    bases = re.findall(r"^FROM (python:[^\s]+)", DOCKERFILE, re.M)
    assert bases and all(b.startswith("python:3.11") for b in bases), bases


def test_entrypoint_and_migrate_wiring_unchanged() -> None:
    """P0-M2 wiring stays: the entrypoint migrates, then runs uvicorn."""
    assert 'ENTRYPOINT ["sh", "/app/infra/docker-entrypoint.sh"]' in DOCKERFILE
    assert 'CMD ["uvicorn", "api.main:app"' in DOCKERFILE
    assert (REPO_ROOT / "infra" / "docker-entrypoint.sh").exists()


def test_no_stray_dockerfiles() -> None:
    """infra/Dockerfile stays the only image definition."""
    found = sorted(
        str(p.relative_to(REPO_ROOT)) for p in Path(REPO_ROOT).rglob("Dockerfile*")
        if "node_modules" not in p.parts and ".venv" not in p.parts
    )
    assert found == ["infra/Dockerfile"]


_PIP_CACHE_MOUNT: str = "--mount=type=cache,id=pip,target=/root/.cache/pip,sharing=locked"


def test_pip_steps_use_buildkit_cache_mount() -> None:
    """Both pip installs reuse downloaded wheels across local rebuilds via a BuildKit cache mount.

    The cache lives on the build host, never in an image layer, and `--no-cache-dir`
    would disable it.
    """
    for name in ("torch-cpu", "builder"):
        stage = _stage(name)
        pip_runs = [r for r in re.split(r"\n(?=RUN )", stage) if r.startswith("RUN ") and "pip install" in r]
        assert pip_runs, f"no pip RUN in {name}"
        for run in pip_runs:
            assert run.startswith(f"RUN {_PIP_CACHE_MOUNT}"), f"{name}: pip RUN lacks the cache mount"
    assert "--no-cache-dir" not in DOCKERFILE


def test_runtime_stage_copies_only_installed_packages() -> None:
    """The runtime image copies /install, not the pip cache."""
    runtime = _stage("runtime")
    assert "COPY --from=builder /install /usr/local" in runtime
    assert ".cache/pip" not in runtime
