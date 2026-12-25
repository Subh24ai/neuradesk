"""Nothing an employee or a company wrote may reach LangSmith."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langsmith import Client, tracing_context

from agents.graph import build_initial_state, graph
from dspy_modules.triage import Triage
from tracing.private import PrivateClient, safe_error, safe_fields

_PRIVATE = {
    "ticket text": "my salary is wrong",
    "email": "jane.doe@corp.example",
    "screenshot": "IMGBASE64DATA",
    "text read from the screenshot": "payslip of November",
    "company document": "SECRETPOLICY",
    "AI answer": "ask payroll for a correction",
}


class _Network:
    """Stands in for the connection to LangSmith and keeps everything sent."""

    def __init__(self) -> None:
        self.sent = b""
        self.headers: dict = {}

    def request(self, _method, _url, **kwargs):
        body = kwargs.get("data") or b""
        self.sent += body if isinstance(body, bytes) else str(body).encode()
        return MagicMock(status_code=200, text="{}")

    def mount(self, *_a) -> None: ...
    def close(self) -> None: ...


async def _trace_a_ticket(client_class: type[Client], *, ai_fails: bool = False) -> bytes:
    """Run a complete ticket with tracing on. Returns what went to LangSmith."""
    network = _Network()
    client = client_class(api_key="x", api_url="http://127.0.0.1:9", session=network,  # type: ignore[arg-type]
                          auto_batch_tracing=False, info={},
                          hide_inputs=False, hide_outputs=False)
    answer = AIMessage(_PRIVATE["AI answer"],
                       usage_metadata={"input_tokens": 1234, "output_tokens": 56, "total_tokens": 1290})
    model = GenericFakeChatModel(messages=iter([answer]))
    retriever = MagicMock()
    retriever.search.return_value = [{"source": "org-kb:HR", "content": _PRIVATE["company document"], "score": 5.0}]
    if ai_fails:
        retriever.search.side_effect = ValueError(f"cannot search for: {_PRIVATE['ticket text']}")
    state = build_initial_state(_PRIVATE["ticket text"], _PRIVATE["email"], "image", raw_image_b64=_PRIVATE["screenshot"],
                                user_email=_PRIVATE["email"], org_kb_docs=["doc-1"])
    with patch("agents.intake_node.classify", return_value=Triage("unknown", 0.9)), \
         patch("agents.intake_node._extract_text_from_image", return_value=_PRIVATE["text read from the screenshot"]), \
         patch("agents.escalation_node._send_escalation_notifications"), \
         patch.dict("os.environ", {"GROQ_API_KEY": "k"}), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.knowledge_node.with_fallback", side_effect=lambda call: call("m")), \
         patch("agents.knowledge_node.ask", side_effect=lambda _m, messages: model.invoke(messages).content), \
         tracing_context(enabled=True, client=client):
        if ai_fails:
            with pytest.raises(ValueError):
                await graph.ainvoke(state)
        else:
            await graph.ainvoke(state)
    return network.sent


@pytest.mark.asyncio
@pytest.mark.parametrize("ai_fails", [False, True])
async def test_no_private_text_is_sent(ai_fails: bool) -> None:
    sent = await _trace_a_ticket(PrivateClient, ai_fails=ai_fails)
    assert b"intake_node" in sent and b"knowledge_node" in sent  # the run itself is traced
    leaked = [name for name, text in _PRIVATE.items() if text.encode() in sent]
    assert leaked == []


@pytest.mark.asyncio
async def test_the_check_above_would_notice_a_leak() -> None:
    """The same ticket with LangSmith's normal client leaks everything."""
    sent = await _trace_a_ticket(Client)
    assert [name for name, text in _PRIVATE.items() if text.encode() not in sent] == []


@pytest.mark.asyncio
async def test_what_is_needed_to_follow_a_run_is_sent() -> None:
    sent = await _trace_a_ticket(PrivateClient)
    for wanted in (b'"ticket_id"', b'"category"', b'"status"', b'"start_time"', b'"end_time"', b"1234"):
        assert wanted in sent, wanted


def test_only_listed_fields_pass() -> None:
    assert safe_fields({"ticket_id": "t", "user_id": "a@b.c", "raw_text": "x", "status": {"nested": "x"}}) == {"ticket_id": "t"}
    assert safe_fields("plain text") == {}
    assert safe_error("ValueError('my salary')\nTraceback: my salary") == "ValueError"


@pytest.mark.parametrize(("trace_content", "expected"), [("false", "PrivateClient"), ("true", "Client")])
def test_the_app_uses_the_private_client_when_tracing_is_on(trace_content: str, expected: str) -> None:
    """In a fresh process, as at a real start, for both LangSmith and LangChain."""
    code = ("import agents.graph; from langsmith.run_trees import get_cached_client; "
            "from langchain_core.tracers.langchain import get_client; "
            "print(type(get_cached_client()).__name__, type(get_client()).__name__)")
    env = {**os.environ, "LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": "x", "TRACE_CONTENT": trace_content,
           "LANGCHAIN_ENDPOINT": "http://127.0.0.1:9", "LANGSMITH_ENDPOINT": "http://127.0.0.1:9"}
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(__file__).parent.parent,
                         capture_output=True, text=True, timeout=120, check=True)
    assert out.stdout.split()[-2:] == [expected, expected]


def test_the_ai_library_writes_no_tickets_to_disk() -> None:
    """DSPy's own cache would keep every ticket in the home folder."""
    import dspy

    import core.dspy_config  # noqa: F401 - sets it up

    assert dspy.cache.enable_memory_cache and not dspy.cache.enable_disk_cache
