"""Shared pytest fixtures for NeuraDesk.

Env vars are set at the very top — before any project imports — so that
module-level reads (ENTERPRISE_API_SECRET, LANGCHAIN_TRACING_V2, etc.)
pick up test values when the modules are first imported by a fixture.
"""

import os
import tempfile
from datetime import date

# The app's module-level SessionLocal (used by the WebSocket handler, background
# worker and admin SSE publisher) binds to DATABASE_URL at import time. Point it
# at a throwaway SQLite file so tests can never read or write a developer's real
# database (and never hang when that database is unavailable).
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp(prefix='neuradesk-tests-')}/app.db"
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("ENTERPRISE_API_SECRET", "test-enterprise-secret")
os.environ.setdefault("API_SECRET_KEY", "test-api-secret-key-32chars!!")
os.environ.setdefault("ENTERPRISE_API_BASE_URL", "http://localhost:8001")
# Most tests check actions with the mock IT/HR system. What happens without one is
# tested in tests/test_honest_actions.py.
os.environ["DEMO_MODE"] = "true"
os.environ["APP_ENV"] = "development"
os.environ["TRACE_CONTENT"] = "false"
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

from unittest.mock import patch

import dspy
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


class _OfflineLM(dspy.LM):
    """Default DSPy LM for tests: fails instantly instead of reaching the network.

    The triage classifier then takes its documented fallback (unknown, 0.0) — the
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
from api.models import Base, OrganizationModel, UserModel, get_db  # noqa: E402
from api.models import engine as _app_engine  # noqa: E402
from api.row_security import _protected, enable_row_security  # noqa: E402
from tests.company import co  # noqa: E402, F401

# Tables for the module-level engine (used outside request-scoped DI).
Base.metadata.create_all(bind=_app_engine)

@pytest.fixture(autouse=True)
def _pin_leave_clock(monkeypatch):
    """Leave tests use December 2026 dates; keep them in the future whenever the suite runs."""
    monkeypatch.setattr("agents.action_node._today", lambda: date(2026, 12, 2))


# ── Database fixtures ─────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def db_engine(tmp_path):
    """Fresh SQLite engine + all tables, dropped and disposed after each test.

    With TEST_ALL_ON_POSTGRES=1 the same tests use TEST_POSTGRES_URL with row-level
    security on, which proves that it doesn't get in the way of any endpoint.
    """
    if os.environ.get("TEST_ALL_ON_POSTGRES") == "1":
        engine = create_engine(os.environ["TEST_POSTGRES_URL"])
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        assert enable_row_security(engine)
        yield engine
        _protected.discard(engine.url)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
        return
    db_file = tmp_path / "neuradesk_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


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


# ── API clients ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def test_client(override_db) -> TestClient:
    """Unauthenticated FastAPI TestClient backed by an isolated SQLite DB."""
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
