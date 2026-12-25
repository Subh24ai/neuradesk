"""The whole ticket is read, however long it is, not only its first 300 characters."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from agents.knowledge_node import _SECTION_CHARS, knowledge_node
from rag.loader import split_text

_STORY = ("I started in the Lisbon office last month and have been setting everything up since then. "
          "My colleagues have been very helpful and most of it works. ")
_QUESTION = "How many days of parental leave do I get?"


def _run(text: str, scores: dict[str, float] | None = None) -> tuple[list[str], str]:
    """Run the knowledge step. Returns the searches made and what the AI was given."""
    searches: list[str] = []
    prompts: list[str] = []

    def search(query: str, **_):
        searches.append(query)
        score = next((s for word, s in (scores or {}).items() if word in query), 1.0)
        return [{"source": "kb", "content": f"Passage {len(searches)}.", "score": score}]

    def ask(_model, messages):
        prompts.append(messages[1].content)
        return "You get 16 weeks."

    retriever = MagicMock()
    retriever.search.side_effect = search
    with patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.knowledge_node.with_fallback", side_effect=lambda call: call("m")), \
         patch("agents.knowledge_node.ask", side_effect=ask):
        knowledge_node({"ticket_id": "t", "category": "unknown", "raw_text": text, "entities": {}})  # type: ignore[typeddict-item]
    return searches, prompts[0]


@pytest.mark.parametrize("length", [450, 1_500, 3_950])
def test_a_question_at_the_end_reaches_search_and_ai(length: int) -> None:
    text = (_STORY * 40)[: length - len(_QUESTION) - 1] + " " + _QUESTION
    searches, prompt = _run(text)
    assert any("parental leave" in q for q in searches)
    assert _QUESTION in prompt
    # The search models ignore what is beyond their limit, so no search may exceed it.
    assert all(len(q) <= _SECTION_CHARS for q in searches)


def test_the_best_passage_of_any_section_comes_first() -> None:
    _, prompt = _run(_STORY * 4 + _QUESTION, scores={"parental": 9.0})
    n = len(split_text(_STORY * 4 + _QUESTION, _SECTION_CHARS))
    excerpts = prompt[prompt.index("Knowledge base excerpts"):]
    assert n > 1 and excerpts.index(f"Passage {n}.") < excerpts.index("Passage 1.")


def test_a_short_ticket_is_still_one_search() -> None:
    searches, _ = _run(_QUESTION)
    assert searches == [_QUESTION]


def test_sections_lose_no_words() -> None:
    """Nor the order of them, also without a single full stop."""
    text = f"{_STORY * 5}{'no full stop here ' * 60}{'x' * 900} end. Last sentence."
    pieces = split_text(text, 400)
    assert "".join("".join(pieces).split()) == "".join(text.split())
    assert all(len(p) <= 400 for p in pieces)
    assert split_text("no full stop here " * 60, 400)[0].endswith(("no", "full", "stop", "here"))


@pytest.mark.asyncio
async def test_the_connected_system_gets_the_whole_description() -> None:
    from agents.action_node import _build_payload

    text = "The office wifi is down. " + "Details. " * 100 + "It is the third floor."
    payload = _build_payload("incident_report", {"user_id": "a@example.com", "raw_text": text, "entities": {}})  # type: ignore[typeddict-item]
    assert "third floor" in str(payload)
