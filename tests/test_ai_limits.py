"""Backup AI models, usage counting and the daily limit per organisation."""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
from api.models import (
    Base,
    OrganizationModel,
    OrgConfigModel,
    OrgUsageModel,
    TicketModel,
    UserModel,
)
from api.usage import LIMIT_REACHED_MESSAGE, _today, limit_reached, record_usage, usage_summary
from core import llm
from core.llm import Model, models, primary_model, with_fallback
from core.usage import Meter, add_tokens, metered

A, B, C = Model("groq", "a"), Model("groq", "b"), Model("openai", "c")


class ApiError(Exception):
    def __init__(self, status_code: int, message: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    llm._paused_until.clear()
    waits: list[float] = []
    monkeypatch.setattr("core.llm_retry.time.sleep", waits.append)
    return waits


def _run(behaviour: dict, candidates=(A, B, C)):
    """Call with_fallback; behaviour maps a model to a value or an error. Returns (answer, asked)."""
    asked = []

    def call(model):
        asked.append(model)
        result = behaviour[model]
        if isinstance(result, list):
            result = result.pop(0) if len(result) > 1 else result[0]
        if isinstance(result, Exception):
            raise result
        return result

    return with_fallback(call, list(candidates)), asked


@pytest.mark.parametrize("error", [
    ApiError(500), ApiError(503), ApiError(401), ApiError(404), ApiError(413), TimeoutError.__new__(TimeoutError),
    ApiError(400, "The model `x` has been decommissioned"),
    ApiError(429, "Please try again in 7m12s"),
])
def test_moves_to_the_next_model(error):
    if isinstance(error, TimeoutError):
        error = type("APITimeoutError", (Exception,), {})()
    assert _run({A: error, B: "answer"}) == ("answer", [A, B])


def test_our_own_mistake_is_not_hidden():
    with pytest.raises(ApiError):
        _run({A: ApiError(400, "bad request"), B: "answer"})


def test_short_wait_stays_on_the_main_model(_fresh):
    answer, asked = _run({A: [ApiError(429, "try again in 1s"), "ok"], B: "other"})
    assert answer == "ok" and asked == [A, A]
    assert sum(_fresh) < 4


def test_failed_model_is_skipped_for_a_while(monkeypatch):
    _run({A: ApiError(503), B: "x"})
    assert _run({A: "back", B: "x"}) == ("x", [B])
    llm._paused_until[A] = 0.0  # the pause is over
    assert _run({A: "back", B: "x"}) == ("back", [A])


def test_all_limited_waits_for_the_one_free_soonest(_fresh):
    answer, asked = _run({
        A: ApiError(429, "try again in 12m"),
        B: [ApiError(429, "try again in 9s"), ApiError(429, "try again in 9s"), "ok"],
    }, (A, B))
    assert answer == "ok" and asked[-1] == B
    assert 9 <= sum(_fresh) <= 25


def test_everything_down_raises_the_error():
    with pytest.raises(ApiError):
        _run({A: ApiError(500), B: ApiError(500), C: ApiError(500)})
    assert _run({A: "ok"}, (A, B, C))[0] == "ok"  # all paused: still tries


def test_backup_list(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(llm._cfg, "llm_fallback_models", None)
    assert [str(m) for m in models()] == ["groq:openai/gpt-oss-20b", "groq:openai/gpt-oss-120b"]
    monkeypatch.setattr(llm._cfg, "llm_fallback_models", "")
    assert len(models()) == 1
    # no OpenAI key, unknown provider and a repeat of the main model are left out
    monkeypatch.setattr(llm._cfg, "llm_fallback_models", "openai, nope:x, groq, groq:other")
    assert [str(m) for m in models()] == ["groq:openai/gpt-oss-20b", "groq:other"]
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert "openai:gpt-4o-mini" in [str(m) for m in models()]


def test_triage_uses_the_backup_model(monkeypatch):
    """The classifier runs on the second model when the first one fails."""
    import dspy

    from dspy_modules import triage

    monkeypatch.setattr(llm, "models", lambda: [A, B])
    monkeypatch.setattr(triage, "primary_model", lambda: A)
    backup = object()
    monkeypatch.setattr(triage, "lm_for", lambda m: backup)

    def classifier(ticket_text):
        if dspy.settings.lm is not backup:
            raise ApiError(503)
        return dspy.Prediction(category="password_reset", confidence=0.9, reasoning="")

    monkeypatch.setattr(triage, "_get_classifier", lambda: classifier)
    assert triage.classify("reset my password")[:2] == ("password_reset", 0.9)
    assert dspy.settings.lm is not backup


def test_meter_counts_only_inside_the_block():
    add_tokens(5)
    with metered() as m:
        add_tokens(10)
        add_tokens(MagicMock())
        add_tokens(None)
    add_tokens(5)
    assert (m.tokens, m.calls) == (10, 1)


def test_dspy_calls_are_counted():
    from core.dspy_config import _History

    history = _History()
    with metered() as m:
        for _ in range(30):
            history.append({"usage": {"total_tokens": 7}})
    assert m.tokens == 210 and len(history) == 20


def test_reused_answers_are_not_counted(monkeypatch):
    """Asking the same thing twice only reaches the provider once."""
    import dspy
    import litellm

    from core.dspy_config import _History

    asked = []
    real = litellm.completion

    def completion(*args, **kwargs):
        asked.append(1)
        return real(*args, **{**kwargs, "mock_response": "hi"})

    monkeypatch.setattr("dspy.clients.lm.litellm.completion", completion)
    lm = dspy.LM("openai/reused-answers-test", api_key="x")
    lm.history = _History()
    with metered() as m:
        lm("same question")
        first = (m.calls, m.tokens)
        lm("same question")
        assert (m.calls, m.tokens) == first and m.calls == 1 == len(asked)
        lm("another question")
    assert m.calls == 2


# ── DSPy: what an upgrade could break without anyone noticing ──────────────────


def _triage_with(monkeypatch, completion):
    """Run the real classifier with the provider call replaced."""
    import dspy

    import core.dspy_config as dc
    import dspy_modules.triage as triage

    monkeypatch.setattr(dc, "_build", dc._build.__wrapped__)  # leave no model behind for other tests
    monkeypatch.setattr(triage, "_classifier", None)
    monkeypatch.setattr("dspy.clients.lm.litellm.completion", completion)
    return dspy.settings.context(lm=dc.lm_for(primary_model()), adapter=dc._Adapter()), triage.predict


def test_classifier_uses_its_trained_examples(monkeypatch):
    """The saved examples must reach the model; without them DSPy only logs a warning."""
    import litellm

    real, sent = litellm.completion, []

    def completion(*args, **kwargs):
        sent.append(kwargs["messages"])
        assert kwargs["temperature"] == 0  # the same ticket is sorted the same way every time
        return real(*args, **{**kwargs, "mock_response":
            "[[ ## category ## ]]\npassword_reset\n\n[[ ## confidence ## ]]\n0.9\n\n"
            "[[ ## reasoning ## ]]\nx\n\n[[ ## other_requests ## ]]\nnone\n\n[[ ## completed ## ]]"})

    context, predict = _triage_with(monkeypatch, completion)
    with context:
        assert predict("I can't remember my password (trained examples)")[:2] == ("password_reset", 0.9)
    assert len(sent) == 1 and len(sent[0]) == 38  # instructions, 18 examples, the ticket


def test_classifier_moves_to_the_backup_when_the_provider_fails(monkeypatch):
    """One call to the failing model, then the backup: DSPy must not hide the error."""
    import litellm

    real, asked = litellm.completion, []

    def completion(*args, **kwargs):
        asked.append(kwargs["model"])
        if len(asked) == 1:
            raise litellm.ServiceUnavailableError("down", "groq", kwargs["model"])
        return real(*args, **{**kwargs, "mock_response":
            "[[ ## category ## ]]\naccess_request\n\n[[ ## confidence ## ]]\n0.8\n\n"
            "[[ ## reasoning ## ]]\nx\n\n[[ ## other_requests ## ]]\nnone\n\n[[ ## completed ## ]]"})

    monkeypatch.setenv("GROQ_API_KEY", "x")
    context, predict = _triage_with(monkeypatch, completion)
    with context:
        assert predict("I need Jira (backup test)")[:2] == ("access_request", 0.8)
    assert asked == ["groq/openai/gpt-oss-20b", "groq/openai/gpt-oss-120b"]


def test_unreadable_answer_is_asked_for_again(monkeypatch):
    """An answer in the wrong format gets a second try in JSON, from the same model."""
    import litellm

    real, asked = litellm.completion, []

    def completion(*args, **kwargs):
        asked.append(kwargs["model"])
        text = "no idea" if len(asked) == 1 else '{"category": "leave_approval", "confidence": 0.7, "reasoning": "x", "other_requests": "none"}'
        return real(*args, **{**kwargs, "mock_response": text})

    context, predict = _triage_with(monkeypatch, completion)
    with context:
        assert predict("Friday off please (format test)")[:2] == ("leave_approval", 0.7)
    assert asked == ["groq/openai/gpt-oss-20b"] * 2


def test_errors_in_the_log_do_not_show_variables(caplog):
    """A traceback names the error, never what the employee wrote."""
    import structlog

    import core.dspy_config  # noqa: F401 - sets up the log

    def handle(ticket_text):
        try:
            raise ValueError("broken")
        except ValueError:
            structlog.get_logger("t").exception("ticket.failed")

    handle("my salary" + " is 100")
    assert "ticket.failed" in caplog.text and "ValueError: broken" in caplog.text
    assert "salary is 100" not in caplog.text


# ── Limit per organisation ────────────────────────────────────────────────────


@pytest.fixture
def db_factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/u.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(main_mod, "SessionLocal", factory)
    monkeypatch.setattr("api.models.SessionLocal", factory)
    with factory() as db:
        for org in ("org-a", "org-b"):
            db.add(OrganizationModel(id=org, name=org, slug=org, invite_code=org))
            db.add(UserModel(id=f"u-{org}", email=f"u@{org}.com", hashed_password="x", org_id=org,
                             is_verified=True))
            db.add(TicketModel(id=f"t-{org}", user_id=f"u-{org}", org_id=org, raw_text="hi", status="processing"))
        db.commit()
    return factory


def test_usage_adds_up_per_day_and_resets(db_factory):
    with db_factory() as db:
        db.add(OrgConfigModel(org_id="org-a", daily_token_limit=100))
        db.add(OrgUsageModel(org_id="org-a", day=_today() - timedelta(days=1), tokens=999, ai_calls=1))
        db.commit()
        assert not limit_reached(db, "org-a")  # yesterday doesn't count
        record_usage(db, "org-a", Meter(tokens=60, calls=2))
        assert not limit_reached(db, "org-a")
        record_usage(db, "org-a", Meter(tokens=60, calls=1))
        assert limit_reached(db, "org-a") and not limit_reached(db, "org-b")
        assert usage_summary(db, "org-a")["tokens_today"] == 120
        db.get(OrgConfigModel, "org-a").daily_token_limit = 0  # no limit
        assert not limit_reached(db, "org-a")


def test_request_limit(db_factory, monkeypatch):
    """Some providers limit requests, not tokens."""
    from api import usage

    monkeypatch.setattr(usage.get_settings(), "org_daily_request_limit", 4)
    with db_factory() as db:
        record_usage(db, "org-a", Meter(tokens=10, calls=3))
        assert not limit_reached(db, "org-a") and usage_summary(db, "org-a")["percent_used"] == 75
        record_usage(db, "org-a", Meter(tokens=10, calls=1))
        assert limit_reached(db, "org-a") and not limit_reached(db, "org-b")


def _graph(tokens: int):
    """A stand-in graph whose node (on a worker thread, like the real ones) uses tokens."""
    import asyncio

    async def astream(state, **_):
        await asyncio.to_thread(add_tokens, tokens)
        yield {"action_node": {**state, "status": "resolved", "resolution": "done"}}

    return MagicMock(astream=astream)


async def test_a_ticket_is_charged_to_its_organisation(db_factory, monkeypatch):
    monkeypatch.setattr(main_mod, "langgraph_graph", _graph(1234))
    await main_mod._process_ticket("t-org-a")
    with db_factory() as db:
        assert usage_summary(db, "org-a")["tokens_today"] == 1234
        assert usage_summary(db, "org-b")["tokens_today"] == 0


async def test_over_the_limit_goes_to_a_person_without_ai(db_factory, monkeypatch):
    with db_factory() as db:
        db.add(OrgConfigModel(org_id="org-a", daily_token_limit=10))
        record_usage(db, "org-a", Meter(tokens=10, calls=1))
    monkeypatch.setattr(main_mod, "langgraph_graph", _graph(50))
    seen = AsyncMock()
    result = await main_mod._process_ticket("t-org-a", on_node=seen)
    assert result["status"] == "escalated"
    assert result["escalation_reason"] == LIMIT_REACHED_MESSAGE
    assert seen.await_args.args[0] == "escalation_node"
    assert (await main_mod._process_ticket("t-org-b"))["status"] == "resolved"  # others unaffected
    with db_factory() as db:
        assert usage_summary(db, "org-a")["tokens_today"] == 10  # no AI was used


async def test_confirmed_action_still_runs_over_the_limit(db_factory, monkeypatch):
    with db_factory() as db:
        db.add(OrgConfigModel(org_id="org-a", daily_token_limit=1))
        record_usage(db, "org-a", Meter(tokens=10, calls=1))
    monkeypatch.setattr(main_mod, "langgraph_graph", _graph(0))
    assert (await main_mod._process_ticket("t-org-a", resume_confirmed=True))["status"] == "resolved"


def test_usage_endpoint_is_admin_only(auth_client, db_engine):
    body = auth_client.get("/admin/usage").json()
    assert body["daily_limit"] == 100_000 and body["tokens_today"] == 0 and body["resets_at"]
    with sessionmaker(bind=db_engine)() as db:
        db.query(UserModel).update({"role": "member"})
        db.commit()
    assert auth_client.get("/admin/usage").status_code == 403


def test_set_limit_script(db_factory, monkeypatch, capsys):
    from scripts import set_usage_limit as script

    monkeypatch.setattr(script, "SessionLocal", db_factory)
    assert script.set_limit("org-b", "500") == 0
    assert script.set_limit("nope", "500") == 1
    assert script.set_limit("org-b", "-5") == 2
    with db_factory() as db:
        assert db.get(OrgConfigModel, "org-b").daily_token_limit == 500


def test_knowledge_answer_counts_tokens(monkeypatch):
    reply = MagicMock(content="hi", usage_metadata={"total_tokens": 42})
    with patch("core.llm.get_llm", return_value=MagicMock(invoke=lambda m: reply)), metered() as m:
        assert llm.ask(A, []) == "hi"
    assert m.tokens == 42
