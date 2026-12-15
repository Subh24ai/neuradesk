"""Tests for dspy_modules.triage — all tests use DummyLM, no real API calls."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import dspy
import pytest
from dspy.utils import DummyLM

from dspy_modules.triage import (
    VALID_CATEGORIES,
    ClassifierNotLoadedError,
    TriageClassifier,
    _get_classifier,
    classify,
    load_classifier,
)

# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _configure_dummy_lm():
    """Configure DSPy with a DummyLM for all tests in this module.

    autouse=True ensures no test accidentally makes a real API call.
    The DummyLM is replaced per-test by the individual fixtures below when a
    different answer set is needed.
    """
    dspy.configure(lm=DummyLM(answers=[
        {"category": "password_reset", "confidence": "0.92", "reasoning": "Default dummy answer."}
    ]))
    yield


def _make_lm(category: str, confidence: str, reasoning: str) -> DummyLM:
    """Return a DummyLM that always answers with the given field values."""
    return DummyLM(answers=[{"category": category, "confidence": confidence, "reasoning": reasoning}])


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestClassify:
    """Unit tests for the public classify() function."""

    def test_classify_returns_valid_category(self) -> None:
        """classify() must return a category that belongs to VALID_CATEGORIES."""
        dspy.configure(lm=_make_lm("password_reset", "0.92", "User forgot password."))
        cat, _ = classify("I can't log in to my computer")
        assert cat in VALID_CATEGORIES

    def test_classify_returns_confidence_float_between_0_and_1(self) -> None:
        """classify() must return a float confidence clamped to [0.0, 1.0]."""
        dspy.configure(lm=_make_lm("access_request", "0.88", "User needs permissions."))
        _, conf = classify("I need access to the production database")
        assert isinstance(conf, float)
        assert 0.0 <= conf <= 1.0

    def test_classify_password_reset(self) -> None:
        """classify() returns ('password_reset', 0.95) for a typical reset ticket."""
        dspy.configure(lm=_make_lm("password_reset", "0.95", "User explicitly forgot password."))
        cat, conf = classify("I forgot my password and need to reset it")
        assert cat == "password_reset"
        assert conf == pytest.approx(0.95)

    def test_classify_access_request(self) -> None:
        """classify() returns 'access_request' for a permissions request."""
        dspy.configure(lm=_make_lm("access_request", "0.91", "User requires system access."))
        cat, _ = classify("Please grant me read access to the analytics data warehouse")
        assert cat == "access_request"

    def test_classify_software_install(self) -> None:
        """classify() returns 'software_install' for an installation request."""
        dspy.configure(lm=_make_lm("software_install", "0.94", "User requests software deployment."))
        cat, _ = classify("I need Docker Desktop installed on my MacBook")
        assert cat == "software_install"

    def test_classify_leave_approval(self) -> None:
        """classify() returns 'leave_approval' for a leave request."""
        dspy.configure(lm=_make_lm("leave_approval", "0.97", "Employee requesting annual leave."))
        cat, _ = classify("I'd like to take annual leave next week")
        assert cat == "leave_approval"

    def test_classify_incident_report(self) -> None:
        """classify() returns 'incident_report' for an outage report."""
        dspy.configure(lm=_make_lm("incident_report", "0.99", "Production service is down."))
        cat, _ = classify("The payment service is completely down, customers can't check out")
        assert cat == "incident_report"

    def test_classify_unknown_category(self) -> None:
        """classify() returns 'unknown' when the LM outputs an unrecognised category."""
        dspy.configure(lm=_make_lm("unknown", "0.60", "Does not match any category."))
        cat, _ = classify("Can you explain the company's side-project IP policy?")
        assert cat == "unknown"

    def test_classify_invalid_category_remapped_to_unknown(self) -> None:
        """An invalid LM category response is silently remapped to 'unknown'."""
        dspy.configure(lm=_make_lm("completely_invalid_label", "0.50", "Bad category."))
        cat, _ = classify("Something completely unrelated")
        assert cat == "unknown"

    def test_confidence_clamped_above_1(self) -> None:
        """Overconfident LM output (>1.0) is clamped to 1.0."""
        dspy.configure(lm=_make_lm("password_reset", "1.5", "Very confident."))
        _, conf = classify("Reset my password")
        assert conf <= 1.0

    def test_confidence_clamped_below_0(self) -> None:
        """Negative LM confidence output is clamped to 0.0."""
        dspy.configure(lm=_make_lm("password_reset", "-0.3", "Negative confidence."))
        _, conf = classify("Reset my password")
        assert conf >= 0.0

    def test_non_numeric_confidence_defaults_to_0_5(self) -> None:
        """DSPy parse failure (e.g. non-numeric confidence) falls back to ('unknown', 0.5).

        DSPy's ChatAdapter enforces float parsing via Pydantic before the Prediction
        reaches application code, so we inject the failure via mock rather than DummyLM.
        """
        with patch.object(TriageClassifier, "forward", side_effect=ValueError("unable to parse float")):
            cat, conf = classify("The server is down")
        assert cat == "unknown"
        assert conf == pytest.approx(0.5)


class TestDestructiveCategories:
    """The three destructive categories are recognised and pass through classify()."""

    def test_new_categories_are_valid(self) -> None:
        """access_revoke, account_lock, account_delete are in VALID_CATEGORIES."""
        assert {"access_revoke", "account_lock", "account_delete"} <= VALID_CATEGORIES

    def test_classify_access_revoke(self) -> None:
        """classify() returns 'access_revoke' for a revocation request."""
        dspy.configure(lm=_make_lm("access_revoke", "0.95", "Removing existing access."))
        cat, _ = classify("Revoke John's VPN access — he left the team")
        assert cat == "access_revoke"

    def test_classify_account_lock(self) -> None:
        """classify() returns 'account_lock' for an account-disable request."""
        dspy.configure(lm=_make_lm("account_lock", "0.96", "Disabling a compromised account."))
        cat, _ = classify("Lock the contractor account immediately — credentials compromised")
        assert cat == "account_lock"

    def test_classify_account_delete(self) -> None:
        """classify() returns 'account_delete' for a permanent deletion request."""
        dspy.configure(lm=_make_lm("account_delete", "0.96", "Permanent account removal."))
        cat, _ = classify("Delete the offboarded user jdoe from all systems")
        assert cat == "account_delete"


class TestCompiledLoad:
    """Loading triage_compiled.json: a failure is never silent."""

    @pytest.fixture(autouse=True)
    def _not_loaded_yet(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Forget the classifier an earlier test loaded; it is kept for the life of the process."""
        monkeypatch.setattr("dspy_modules.triage._classifier", None)
        monkeypatch.setattr("dspy_modules.triage._compiled", False)

    @pytest.fixture(params=["missing", "corrupt", "another DSPy version", "no examples"])
    def broken_file(self, request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every way the compiled file has been seen to fail."""
        path = tmp_path / "triage_compiled.json"
        if request.param == "corrupt":
            path.write_text("{ this is not valid json !!!", encoding="utf-8")
        elif request.param == "another DSPy version":
            path.write_text(json.dumps({"metadata": {"dependency_versions": {}}}), encoding="utf-8")
        elif request.param == "no examples":
            TriageClassifier().save(str(path))
        monkeypatch.setattr("dspy_modules.triage._COMPILED_PATH", path)

    @pytest.mark.parametrize("mode", ["development", "production"])
    def test_the_compiled_file_in_the_repo_loads(self, mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """With the installed DSPy, its worked examples are there."""
        monkeypatch.setenv("APP_ENV", mode)
        assert load_classifier() is True
        assert len(_get_classifier().predict.demos) == 16

    def test_development_falls_back_and_says_so(self, broken_file: None) -> None:
        """A developer can go on without it; the caller learns that it isn't loaded."""
        assert load_classifier() is False
        assert isinstance(_get_classifier(), TriageClassifier)
        assert load_classifier() is False  # still, now that the fallback is in memory

    def test_anywhere_else_it_is_an_error(self, broken_file: None, monkeypatch: pytest.MonkeyPatch) -> None:
        """No ticket is classified with a shorter prompt than the one that was measured."""
        monkeypatch.setenv("APP_ENV", "production")
        with pytest.raises(ClassifierNotLoadedError):
            load_classifier()
        with pytest.raises(ClassifierNotLoadedError):
            classify("I forgot my password")


# ── The installed DSPy and litellm, without a dummy model ─────────────────────


@pytest.fixture
def fake_groq() -> Iterator[str]:
    """A local server that answers like Groq's chat API. Yields its base URL."""
    answer = (
        "[[ ## category ## ]]\naccount_lock\n\n[[ ## confidence ## ]]\n0.9\n\n"
        "[[ ## reasoning ## ]]\nAsked to lock an account.\n\n[[ ## completed ## ]]"
    )

    class _Handler(BaseHTTPRequestHandler):
        """Give the same answer to every request."""

        def do_POST(self) -> None:
            """Answer a chat completion."""
            self.rfile.read(int(self.headers["content-length"]))
            body = json.dumps({
                "id": "x", "object": "chat.completion", "created": 1, "model": "test-model",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": answer}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """Keep the test output quiet."""

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()
    server.server_close()


def test_installed_litellm_can_call_groq(fake_groq: str) -> None:
    """The installed litellm knows Groq and works with DSPy.

    Every other test uses a dummy model, so they pass with a litellm that can't make a single call.
    """
    dspy.configure(lm=dspy.LM("groq/test-model", api_key="fake", api_base=fake_groq, cache=False, num_retries=0))
    assert classify("Please lock this account")[0] == "account_lock"
