# Vendored wheels

## `litellm-1.49.1-py3-none-any.whl`

| | |
|---|---|
| Source | https://github.com/BerriAI/litellm, tag `v1.49.1` |
| Commit | `d28c6b390ca19d50ba52985988b4e005383ae281` |
| Built with | Python 3.11, `poetry-core==1.9.0`, the version that built PyPI's wheel |
| SHA-256 | `d7f871ef032f10743b995cf628a3b2ec15a0d79923791e2097d96b4549eadefb` |
| Licence | MIT (the `LICENSE` file is in the wheel) |

**Why it is here.** PyPI no longer has any `litellm` from 1.15 to 1.52, and `dspy==2.5.17` allows at most
1.49.1. Without this file, pip picks a 2023 version that can't call Groq, or one that crashes at import.
Newer versions need a DSPy upgrade, which changes the triage prompt and can't load
`dspy_modules/triage_compiled.json`.

**What was checked** (2026-12-15)

- All 435 files under `litellm/`, and the package metadata, are identical to a copy of 1.49.1 installed
  earlier from PyPI. That copy matches the hashes PyPI's wheel recorded.
- The only extra file is litellm's own `requirements.txt`.
- Two separate builds gave the same SHA-256.

**Don't rebuild it with a newer `poetry-core`.** 2.x also packs the repository's `enterprise/` folder, which
is under a commercial licence and must not be published here. `tests/test_locked_installs.py` checks for it.

**How to build it again**

```bash
docker run --rm -v "$PWD/vendor/wheels:/out" python:3.11-slim sh -ec '
  apt-get -qq update && apt-get -qq install -y git
  git init -q /s && cd /s
  git fetch -q --depth 1 https://github.com/BerriAI/litellm d28c6b390ca19d50ba52985988b4e005383ae281
  git checkout -q FETCH_HEAD
  export SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)
  pip install -q poetry-core==1.9.0 wheel
  pip wheel -q --no-deps --no-build-isolation -w /out .'
```

**When it goes away.** In B3, with the DSPy upgrade (docs/v2/ROADMAP.md). Then delete this folder.
