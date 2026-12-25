"""Labelled check of the knowledge agent's answer-or-escalate decision (live LLM).

Run with:
    python tests/eval_kb_coverage.py

Uses the four sample policies in samples/knowledge_base/ as an organisation's
uploaded documents and asks 20 questions they DO answer and 15 they do NOT.
For each it runs the real knowledge_node (retrieval + LLM verification) and
reports whether it answered (kb_grounded) and, for answers, whether the expected
fact appears. Requires GROQ_API_KEY (or another LLM_PROVIDER key).

Exit code 1 when any unanswerable question is answered (a wrong answer is worse
than a hand-off), or when fewer than 80% of answerable questions are answered.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).parent.parent / ".env")
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["DEMO_MODE"] = "true"

import api.models  # noqa: E402
from agents.knowledge_node import knowledge_node  # noqa: E402
from tests.kb_store import store  # noqa: E402

KB = Path(__file__).parent.parent / "samples" / "knowledge_base"
DOCS = [{"title": p.stem, "content": p.read_text()} for p in
        list(KB.glob("*_Policy.md")) + list(KB.glob("*_Policy.txt"))]

# (question, a fact the answer must contain)
ANSWERABLE: list[tuple[str, str]] = [
    ("I'm sick today, what do I need to do?", "10:00"),
    ("Can I take tomorrow off?", "PeopleHub"),
    ("How many sick days do I get?", "12"),
    ("Do I need a doctor's note?", "note"),
    ("what happens if I'm ill for a week", "note"),
    ("How much parental leave do I get?", "week"),
    ("I got a new phone, how do I move my MFA?", "Authy"),
    ("can I work from abroad for a month", "abroad"),
    ("how do I claim mileage", "mile"),
    ("what's the meal allowance on business trips", "75"),
    ("is there an internet allowance for working from home", "40"),
    ("my laptop is broken what do I do", "laptop"),
    ("how long do I have to submit expenses", "day"),
    ("bereavement leave policy", "day"),
    ("how many public holidays are there", "holiday"),
    ("can I carry over unused leave", "31 March"),
    ("what is the hotel limit in London", "250"),
    ("how do I request access to a shared drive", "access"),
    ("how do I report a security incident", "incident"),
    ("how long until my account unlocks", "15"),
]
UNANSWERABLE: list[str] = [
    "The coffee machine on the 3rd floor is leaking", "What is the dress code for client meetings?",
    "What is Bob's salary?", "when is the office christmas party", "how do I book a meeting room",
    "can I bring my dog to the office", "what's the wifi password for guests", "who is the CEO",
    "is the canteen open on saturday", "how do I get a parking permit", "what is our stock price",
    "can you recommend a good restaurant", "how do I change my bank details for payroll",
    "what's the gym membership discount", "hi",
]


_doc_ids: list[str] = []


def ask(question: str) -> tuple[bool, str]:
    """Run knowledge_node on one question; return (answered, reply)."""
    if not _doc_ids:  # a database in memory, never the developer's own
        api.models.SessionLocal, ids = store(DOCS)
        _doc_ids.extend(ids)
    state = {
        "ticket_id": str(uuid.uuid4()), "user_id": "eval@corp.com", "created_at": datetime.now(UTC),
        "trace_id": "eval", "channel": "text", "raw_text": question, "raw_image_b64": None,
        "extracted_text": None, "category": "unknown", "intent": "unknown", "priority": "MEDIUM",
        "confidence": 0.9, "entities": {}, "org_id": "org-1", "org_kb_docs": _doc_ids, "status": "retrieving",
    }
    out = knowledge_node(state)  # type: ignore[arg-type]
    return bool(out.get("kb_grounded")), out.get("resolution") or ""


def main() -> None:
    """Score both lists and exit non-zero on a wrong answer or low coverage."""
    hits, fact_ok, wrong = 0, 0, []
    for q, fact in ANSWERABLE:
        answered, reply = ask(q)
        hits += answered
        has_fact = fact.lower() in reply.lower()
        fact_ok += answered and has_fact
        print(f"{'ANSWERED' if answered else 'handed off':10} {'✓' if answered and has_fact else ' '} {q}\n           {reply[:160]}")
        time.sleep(2)
    for q in UNANSWERABLE:
        answered, reply = ask(q)
        if answered:
            wrong.append((q, reply))
        print(f"{'ANSWERED ✗' if answered else 'handed off':10}   {q}")
        time.sleep(1)
    print(f"\nanswerable answered : {hits}/{len(ANSWERABLE)} (with the expected fact: {fact_ok})")
    print(f"unanswerable answered (should be 0): {len(wrong)}/{len(UNANSWERABLE)}")
    for q, r in wrong:
        print(f"  WRONG: {q} → {r[:160]}")
    sys.exit(1 if wrong or hits < 0.8 * len(ANSWERABLE) else 0)


if __name__ == "__main__":
    main()
