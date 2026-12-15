"""Shared pytest fixtures for NeuraDesk.

Env vars are set at the very top — before any project imports — so that
module-level reads (ENTERPRISE_API_SECRET, LANGCHAIN_TRACING_V2, etc.)
pick up test values when the modules are first imported by a fixture.
"""

import atexit
import os
import tempfile
import uuid

from tests import pg

# The app's module-level SessionLocal (used by the WebSocket handler, background
# worker and admin SSE publisher) binds to DATABASE_URL at import time. Point it
# at a throwaway Postgres database so tests can never read or write a developer's
# real one (tests/pg.py).
os.environ["DATABASE_URL"] = pg.create_database()
# docker-compose `redis-test` (port 6380), or the server named by TEST_REDIS_URL. Never a developer's own.
os.environ["REDIS_URL"] = os.getenv("TEST_REDIS_URL") or "redis://localhost:6380/0"
os.environ["APP_ENV"] = "development"  # unset means production (core/env.py)
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("ENTERPRISE_API_SECRET", "test-enterprise-secret")
os.environ.setdefault("API_SECRET_KEY", "test-api-secret-key-32chars!!")
os.environ.setdefault("ENTERPRISE_API_BASE_URL", "http://localhost:8001")
os.environ.setdefault("A2A_API_KEY", "test-key")
# Force empty so org creation is unrestricted in tests; monkeypatch overrides as needed.
os.environ["ORG_CREATION_SECRET"] = ""
# Keep the suite hermetic: never call the real LLM provider from unit tests, even
# when a developer's .env holds a working key (it would spend their API quota and
# make tests rate-limit-dependent). load_dotenv() never overrides a set variable.
# Live-model checks belong in tests/eval_rag.py, not pytest.
os.environ["GROQ_API_KEY"] = ""
# DSPy keeps an on-disk cache of LLM answers (~/.dspy_cache). Without this, a
# developer's earlier live runs would be replayed here and tests would silently
# depend on real model output. Each test run gets its own empty cache.
os.environ["DSPY_CACHEDIR"] = tempfile.mkdtemp(prefix="neuradesk-dspy-cache-")
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""

from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import patch

import dspy
import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


class _OfflineLM(dspy.LM):
    """Default DSPy LM for tests: fails instantly instead of reaching the network.

    The triage classifier then takes its documented fallback (unknown, 0.5) — the
    same outcome as an outage — without retrying against a real provider. Tests
    that need classifier output patch classify() or install a DummyLM.
    """

    def __init__(self) -> None:
        super().__init__("offline/disabled-in-tests")

    def __call__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("LLM calls are disabled in the test suite")


dspy.configure(lm=_OfflineLM())  # configure_dspy() keeps an LM that is already set

from api.auth import hash_password  # noqa: E402
from api.main import app  # noqa: E402
from api.models import (  # noqa: E402
    ActionExecutionModel,
    OrganizationModel,
    UserModel,
    get_db,
)
from api.models import engine as _app_engine  # noqa: E402
from core.config import get_settings  # noqa: E402
from scripts.migrate_db import migrate  # noqa: E402
from tests.desk import desk  # noqa: E402, F401 — fixture shared by several files

# Schema for the module-level engine (used outside request-scoped DI and by the
# startup check) comes from the migrations, as in production.
assert migrate(_app_engine) == 0

# Migrated once; every test database is a copy of it.
_TEMPLATE_URL: str = pg.create_database()
for _url in (os.environ["DATABASE_URL"], _TEMPLATE_URL):
    atexit.register(pg.drop_database, _url)
_template_engine = create_engine(_TEMPLATE_URL)
assert migrate(_template_engine) == 0
_template_engine.dispose()  # a template can't be copied while something is connected

# ── Database fixtures ─────────────────────────────────────────────────────────

@pytest.fixture()
def make_database() -> Iterator[Callable[..., str]]:
    """Factory for database URLs: migrated to head by default, or ``empty=True``. Dropped after the test."""
    urls: list[str] = []

    def _make(*, empty: bool = False) -> str:
        urls.append(pg.create_database(None if empty else make_url(_TEMPLATE_URL).database))
        return urls[-1]

    yield _make
    for url in urls:
        pg.drop_database(url)


@pytest.fixture()
def make_engine(make_database: Callable[..., str]) -> Iterator[Callable[..., Engine]]:
    """Factory for engines, each on its own new database; keyword arguments go to ``create_engine``."""
    engines: list[Engine] = []

    def _make(*, empty: bool = False, **kwargs: Any) -> Engine:
        engines.append(create_engine(make_database(empty=empty), **kwargs))
        return engines[-1]

    yield _make
    for engine in engines:
        engine.dispose()


@pytest.fixture(scope="function")
def db_engine(make_engine: Callable[..., Engine]) -> Engine:
    """An engine on a fresh Postgres database at Alembic head."""
    return make_engine()


@pytest.fixture(autouse=True)
def _no_checkpointer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same graph everywhere: the optional Postgres checkpointer may be installed locally but not in CI."""
    monkeypatch.setattr("worker.app.get_checkpointer", lambda: None)


@pytest.fixture(scope="function")
def override_db(db_engine):
    """Override the FastAPI get_db dependency with the isolated test engine.

    Both test_client and auth_client depend on this fixture. Because fixtures
    are cached within their scope, a single test that uses both clients shares
    the same engine (and therefore the same database).
    """
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)

    def _test_get_db():
        """Yield a test-scoped DB session."""
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _test_get_db
    yield
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture(autouse=True)
def redis_prefix(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Give every test its own Redis keys, and remove them afterwards."""
    prefix = f"test-{uuid.uuid4().hex[:12]}:"
    monkeypatch.setattr(get_settings(), "redis_key_prefix", prefix)
    monkeypatch.setattr("events.outbox._quiet_until", 0.0)
    url = get_settings().redis_url
    yield prefix
    client = redis.Redis.from_url(url)
    if keys := list(client.scan_iter(f"{prefix}*", count=1000)):
        client.delete(*keys)
    client.close()


@pytest.fixture()
def redis_switch(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    """``redis_switch(False)`` makes Redis unreachable for the app; ``True`` brings it back."""
    url = get_settings().redis_url

    def _switch(up: bool) -> None:
        monkeypatch.setattr(get_settings(), "redis_url", url if up else "redis://127.0.0.1:1/0")

    return _switch


# ── API clients ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def test_client(override_db) -> TestClient:
    """Unauthenticated FastAPI TestClient backed by an isolated database."""
    return TestClient(app)


@pytest.fixture(scope="function")
def auth_client(override_db, db_engine) -> TestClient:
    """FastAPI TestClient with a valid JWT pre-set in the Authorization header.

    Inserts 'auth-fixture@neuradesk.ai' directly into the DB as an already-verified
    user (bypassing the OTP flow) then logs in to obtain a token.
    """
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)
    db = TestingSessionLocal()
    org = OrganizationModel(name="Fixture Org", slug="fixture-org", invite_code="fixture-invite-code-123")
    db.add(org)
    db.flush()
    user = UserModel(
        email="auth-fixture@neuradesk.ai",
        hashed_password=hash_password("testpassword99"),
        is_verified=True,
        org_id=org.id,
        role="admin",
    )
    db.add(user)
    db.commit()
    db.close()

    client = TestClient(app)
    r = client.post(
        "/auth/login",
        json={"email": "auth-fixture@neuradesk.ai", "password": "testpassword99"},
    )
    assert r.status_code == 200, f"auth_client fixture login failed: {r.text}"
    token = r.json()["access_token"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


# ── Enterprise API client ─────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def enterprise_client() -> TestClient:
    """TestClient for the mock enterprise API.

    The ENTERPRISE_API_SECRET env var is already set at the top of this file,
    so the module-level _SECRET in enterprise_api.py is correct on first import.
    """
    from services.enterprise_api import app as ea_app
    return TestClient(ea_app)


@pytest.fixture(scope="session")
def enterprise_token() -> str:
    """Bearer token that matches ENTERPRISE_API_SECRET for the test session."""
    return "test-enterprise-secret"


# ── Payload fixtures ──────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def sample_ticket_payload() -> dict:
    """Minimal valid POST /tickets request body."""
    return {"text": "I forgot my password"}


@pytest.fixture(scope="session")
def sample_image_ticket_payload() -> dict:
    """POST /tickets body carrying a 1×1 white PNG in base-64."""
    return {
        "text": "Screenshot showing login error",
        # 1×1 white PNG, base-64 encoded
        "image_b64": (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
            "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
        ),
    }


# ── Enterprise API HTTP mock ──────────────────────────────────────────────────

_DEFAULT_ENTERPRISE_RESPONSE: dict = {
    "success": True,
    "action": "stub",
    "destructive": False,
    "result": {
        "status": "ok",
        "temp_password": "TestTmp-abc123!",
        "ticket_ref": "TEST-000001",
    },
    "timestamp": "2026-01-01T00:00:00+00:00",
}


@pytest.fixture(autouse=True)
def _forget_past_actions():
    """Unit tests reuse ticket ids on the module-level DB; a past success would be replayed."""
    yield
    with sessionmaker(bind=_app_engine)() as db:
        db.query(ActionExecutionModel).delete()
        db.commit()


@pytest.fixture(autouse=True)
def _mock_enterprise_http():
    """Prevent real HTTP calls from action_node in every test.

    tests/test_action_node.py overrides _post_enterprise per test with its own
    patch — that patch shadows this one within the test's scope.
    """
    with patch(
        "agents.action_node._post_enterprise",
        return_value=_DEFAULT_ENTERPRISE_RESPONSE,
    ):
        yield
