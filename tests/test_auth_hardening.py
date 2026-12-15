"""Audit problem 4: account takeover through sign-in and password-reset codes."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

import api.auth as auth_module
from api.auth import auth_router, hash_password
from api.models import UserModel

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_EMAIL: str = "victim@corp-example.com"


@pytest.fixture
def victim(db_engine: Engine) -> str:
    """A user with a pending code ``123456``; returns the user id."""
    with Session(db_engine) as db:
        user = UserModel(
            email=_EMAIL, hashed_password=hash_password("old-password-1"), is_verified=True,
            otp="123456", otp_expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        db.add(user)
        db.commit()
        return user.id


@pytest.fixture
def limits_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Rate limits as in production, with empty counters before and after."""
    monkeypatch.setattr(auth_module._limiter, "enabled", True)
    auth_module._limiter.reset()
    yield
    auth_module._limiter.reset()


def _attempts(engine: Engine, user_id: str) -> int:
    """Attempts recorded in the database."""
    with Session(engine) as db:
        return db.get(UserModel, user_id).otp_attempts


def _reset(client: TestClient, code: str) -> int:
    """Try one reset code; return the HTTP status."""
    return client.post(
        "/auth/reset-password", json={"email": _EMAIL, "otp": code, "new_password": "new-password-1"}
    ).status_code


# ── Atomic counting ───────────────────────────────────────────────────────────


def test_20_parallel_wrong_reset_codes_count_as_20(
    test_client: TestClient, db_engine: Engine, victim: str
) -> None:
    """Parallel guesses can't share one read of the counter: 20 guesses record 20 attempts."""
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda i: _reset(test_client, f"9{i:05d}"), range(20)))
    assert _attempts(db_engine, victim) == 20
    assert codes.count(400) == 5  # only five were ever compared with the code
    assert codes.count(429) == 15


def test_20_parallel_wrong_verify_codes_count_as_20(
    test_client: TestClient, db_engine: Engine, victim: str
) -> None:
    """The sign-up code uses the same atomic counter."""
    with Session(db_engine) as db:
        db.get(UserModel, victim).is_verified = False
        db.commit()
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(
            lambda i: test_client.post("/auth/verify-otp", json={"email": _EMAIL, "otp": f"9{i:05d}"}).status_code,
            range(20),
        ))
    assert _attempts(db_engine, victim) == 20
    assert codes.count(400) == 5


def test_correct_code_is_refused_after_lockout(test_client: TestClient, victim: str) -> None:
    """Once five wrong codes were tried, even the right one no longer works."""
    for i in range(5):
        assert _reset(test_client, f"9{i:05d}") == 400
    assert _reset(test_client, "123456") == 429


# ── Rate limits ───────────────────────────────────────────────────────────────


def test_reset_password_is_limited_per_account(
    test_client: TestClient, victim: str, limits_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Changing IP address does not buy more guesses against one account."""
    ips = iter(f"10.0.0.{i}" for i in range(1, 200))
    monkeypatch.setattr(auth_module, "client_ip", lambda request: next(ips))
    bodies = [
        test_client.post("/auth/reset-password",
                         json={"email": _EMAIL, "otp": "999999", "new_password": "new-password-1"}).json()
        for _ in range(30)
    ]
    assert bodies[-1]["detail"]["code"] == "RATE_LIMITED"


def test_forgot_password_is_limited_per_account(
    test_client: TestClient, victim: str, limits_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New codes reset the attempt counter, so asking for them is limited per account too."""
    ips = iter(f"10.0.0.{i}" for i in range(1, 200))
    monkeypatch.setattr(auth_module, "client_ip", lambda request: next(ips))
    codes = [test_client.post("/auth/forgot-password", json={"email": _EMAIL.upper()}).status_code for _ in range(8)]
    assert codes[0] == 200 and codes[-1] == 429


def test_login_is_limited_per_ip_across_accounts(test_client: TestClient, limits_on: None) -> None:
    """One address trying many accounts is stopped, with a message the sign-in form can show."""
    responses = [
        test_client.post("/auth/login", json={"email": f"u{i}@corp-example.com", "password": "guess-guess"})
        for i in range(40)
    ]
    assert responses[-1].status_code == 429
    assert responses[-1].json()["detail"]["error"]
    assert int(responses[-1].headers["Retry-After"]) > 0


_AUTH_ROUTES = sorted(
    (next(iter(r.methods)), r.path) for r in auth_router.routes  # type: ignore[attr-defined]
)


@pytest.mark.parametrize(("method", "path"), _AUTH_ROUTES)
def test_every_auth_endpoint_is_limited(
    auth_client: TestClient, limits_on: None, method: str, path: str
) -> None:
    """No auth endpoint accepts unlimited requests, whatever its answer is."""
    url = path.replace("{jti}", "none")
    last = 0
    for _ in range(200):
        last = auth_client.request(method, url).status_code
        if last == 429:
            break
    assert last == 429


# ── Safe default mode ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("env", [None, "", "staging", "production"])
def test_code_is_never_returned_unless_development_is_explicit(
    test_client: TestClient, victim: str, monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    """Without SMTP and with APP_ENV unset, the reset code stays on the server."""
    for var in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"):
        monkeypatch.delenv(var, raising=False)
    if env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", env)
    assert test_client.post("/auth/forgot-password", json={"email": _EMAIL}).json()["dev_otp"] is None


def test_code_is_returned_in_explicit_development(
    test_client: TestClient, victim: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Local development without SMTP keeps working."""
    for var in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    assert test_client.post("/auth/forgot-password", json={"email": _EMAIL}).json()["dev_otp"]


def test_unset_app_env_behaves_like_production(tmp_path: Path, make_database: Any) -> None:
    """Unset means production: limits on, API docs off, and no start without a signing key."""
    env = {k: v for k, v in os.environ.items() if k not in ("APP_ENV", "API_SECRET_KEY")}
    env.update(PYTHONPATH=str(_REPO_ROOT), DATABASE_URL=make_database())
    # tmp_path as working directory and dotenv off: a developer's .env must not leak in.
    prelude = "import dotenv; dotenv.load_dotenv = lambda *a, **k: False\n"
    no_key = subprocess.run([sys.executable, "-c", prelude + "import api.auth"], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=120)
    assert no_key.returncode != 0 and "API_SECRET_KEY must be set" in no_key.stderr

    with_key = subprocess.run(
        [sys.executable, "-c", prelude + "from api.main import app; from core.ratelimit import limiter; print(limiter.enabled, app.docs_url)"],
        cwd=tmp_path, env={**env, "API_SECRET_KEY": "k" * 32}, capture_output=True, text=True, timeout=120,
    )
    assert with_key.stdout.strip().endswith("True None"), with_key.stderr
