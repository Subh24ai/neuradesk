"""Does one AI call tell a single request from several? Uses the real AI model.

    python -m tests.eval_requests

Costs one AI request per ticket (40, about 2,000 tokens each). Free Groq plans need
roughly ten minutes for it, because of their limit per minute.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.update(LANGCHAIN_TRACING_V2="false", LLM_FALLBACK_MODELS="", LLM_RATE_LIMIT_MAX_WAIT="150")

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).parent.parent / ".env")

import dspy  # noqa: E402

import agents.intake_node as intake  # noqa: E402
from agents.graph import build_initial_state  # noqa: E402
from core.usage import metered  # noqa: E402
from dspy_modules.triage import predict  # noqa: E402

# None of these is in the classifier's examples or instructions.
SINGLE: list[tuple[str, str]] = [
    ("I forgot my password and can't sign in", "password_reset"),
    ("My password expired and now Outlook keeps asking for it", "password_reset"),
    ("I got locked out after typing my password wrong and need a new one", "password_reset"),
    ("Could you give me access to Confluence and Jira?", "access_request"),
    ("I joined the design team and need access to their shared drive", "access_request"),
    ("Please install Figma and Miro on my laptop", "software_install"),
    ("I need Postman installed, and it has to be the latest version", "software_install"),
    ("I'd like to take annual leave on 11 and 12 March", "leave_approval"),
    ("I'm ill and won't be in today, so please record a sick day", "leave_approval"),
    ("The printer on floor 3 is jammed and shows a red light", "incident_report"),
    ("Video calls freeze and then the sound drops too", "incident_report"),
    ("The wifi is down. Nobody on our floor can work.", "incident_report"),
    ("Email is slow and attachments won't open since this morning", "incident_report"),
    ("How much notice do I give and who approves parental leave?", "unknown"),
    ("What is the limit for hotel costs, and do I need receipts?", "unknown"),
    ("Can I work from abroad and for how long?", "unknown"),
    ("I've changed teams and no longer need access to the finance folder, please remove it", "access_revoke"),
    ("My phone was stolen and I'm worried, please lock my account", "account_lock"),
    ("Hi team, hope you're well. I can't remember my password. Thanks and have a nice day!", "password_reset"),
    ("I need VPN access and I need it before Monday because I'm travelling", "access_request"),
]
# (ticket, category and a word of each of the two requests)
DOUBLE: list[tuple[str, dict[str, str]]] = [
    ("Please reset my password and also install Figma", {"password_reset": "password", "software_install": "figma"}),
    ("I need access to Jira. I also want to take leave on 11 March", {"access_request": "jira", "leave_approval": "leave"}),
    ("The printer on floor 3 is broken and I need Postman installed", {"incident_report": "printer", "software_install": "postman"}),
    ("Install Miro on my laptop, and how many vacation days do I get?", {"software_install": "miro", "unknown": "vacation"}),
    ("I forgot my password. Can you also give me access to the marketing drive?", {"password_reset": "password", "access_request": "marketing"}),
    ("Book me off on 14 April and install Notion please", {"leave_approval": "14 april", "software_install": "notion"}),
    ("Wifi is down on the second floor. Separately, I need access to Tableau", {"incident_report": "wifi", "access_request": "tableau"}),
    ("What is the expense limit for dinners? And please reset my password", {"unknown": "dinners", "password_reset": "password"}),
    ("Remove my access to the old CRM and give me access to Salesforce", {"access_revoke": "crm", "access_request": "salesforce"}),
    ("I need Docker installed\nMy monitor also flickers all day", {"software_install": "docker", "incident_report": "flickers"}),
    ("can u reset my pw, plus i need zoom installed", {"password_reset": "pw", "software_install": "zoom"}),
    ("I'm sick today, please log it. Also the VPN keeps disconnecting", {"leave_approval": "sick", "incident_report": "vpn"}),
    ("Give me access to GitHub and tell me how parental leave works", {"access_request": "github", "unknown": "parental"}),
    ("Sign-in fails because I forgot my password, and Excel crashes when I open a file", {"password_reset": "password", "incident_report": "excel"}),
    ("I'd like 3 June off. Could someone install Slack for me too?", {"leave_approval": "3 june", "software_install": "slack"}),
    ("How do I claim travel costs? Also I need access to the travel portal", {"unknown": "claim", "access_request": "portal"}),
    ("Need Photoshop installed; need access to the brand assets folder", {"software_install": "photoshop", "access_request": "brand"}),
    ("The lift badge reader is broken. I would also like to take Friday off", {"incident_report": "badge", "leave_approval": "friday"}),
    ("Please lock my account, my laptop was stolen. And what does the travel insurance cover?", {"account_lock": "lock", "unknown": "insurance"}),
    ("My password doesn't work and I want to book leave from 5 to 9 May", {"password_reset": "password", "leave_approval": "5 to 9 may"}),
]


def _run(text: str) -> tuple[dict, int, int]:
    """Intake's result for a ticket, with the number of AI calls and tokens."""
    calls = 0

    def counted(ticket: str):
        nonlocal calls
        calls += 1
        return predict(ticket)

    with patch.object(intake, "classify", side_effect=counted), metered() as meter:
        out = intake.intake_node(build_initial_state(text, "sam@example.com", "text"))
    return out, calls, meter.tokens


def _verdict(out: dict, wanted: dict[str, str]) -> str:
    """right; person (safe, nothing is carried out); or lost/wrong."""
    kept, extras = (out.get("extracted_text") or out["raw_text"]).lower(), [e.lower() for e in out.get("extra_requests") or []]
    if out["confidence"] < 0.6:
        return "person"
    if len(wanted) == 1:
        return "right" if not extras and out["category"] in wanted else "wrong"
    if len(extras) == 1 and out["category"] in wanted:
        own = wanted[out["category"]]
        other = next(word for category, word in wanted.items() if category != out["category"])
        return "right" if own in kept and own not in extras[0] and other in extras[0] and other not in kept else "wrong"
    return "wrong"


def main() -> int:
    """Print every ticket that isn't right and the totals."""
    dspy.configure_cache(enable_disk_cache=False, enable_memory_cache=False)
    results: dict[str, list[tuple[str, int, int]]] = {"single": [], "double": []}
    tickets = [(t, {c: ""}) for t, c in SINGLE] + DOUBLE
    for i in [n for pair in zip(range(20), range(20, 40), strict=True) for n in pair]:
        text, wanted = tickets[i]
        kind = "single" if len(wanted) == 1 else "double"
        try:
            out, calls, tokens = _run(text)
        except Exception as exc:
            print(f"The AI provider failed: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            return 2
        verdict = _verdict(out, wanted)
        results[kind].append((verdict, calls, tokens))
        if verdict != "right":
            print(f"  {kind} {verdict}: {text!r} → {out['category']} {out['confidence']} "
                  f"extra={out.get('extra_requests')}", flush=True)
    for kind, rows in results.items():
        count = {v: sum(r[0] == v for r in rows) for v in ("right", "person", "wrong")}
        print(f"{kind}: {count} of {len(rows)}, at most {max(r[1] for r in rows)} AI call(s), "
              f"{sum(r[2] for r in rows) // len(rows)} tokens each", flush=True)
    wrong = sum(r[0] == "wrong" for rows in results.values() for r in rows)
    return 0 if wrong <= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
