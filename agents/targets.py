"""Who and what a ticket is about: the typed target of an enterprise action.

The requester is always the signed-in user (JWT). Ticket text can only *narrow* what
may happen: it names the resources, which must match the configured catalogue, and it
can show that the ticket concerns somebody else, in which case nothing is automated.

The user check works from positive evidence. Names cannot be recognised in general
("zork", a lower-case "bob", a French sentence), so instead of looking for names, every
word in a position that says whose account it is ("password for ___", "reset ___
password", "give ___ access") must be an ordinary known word. Anything else is
"unclear", and unclear tickets go to a human. A false alarm costs someone a glance;
a miss acts on the wrong account.
"""

from __future__ import annotations

import re
from typing import Literal

import structlog
from sqlalchemy import func, or_
from typing_extensions import TypedDict

from core.config import get_settings

log = structlog.get_logger(__name__)


class TargetUser(TypedDict):
    """Whose account a ticket is about, and the words that decided it."""

    who: Literal["self", "other", "unclear"]
    phrase: str


class TargetResources(TypedDict):
    """Resources a ticket names: catalogue names, and names not in the catalogue."""

    known: list[str]
    unknown: list[str]


# ── Requests about someone else, with no email named ─────────────────────────
# The email check above only sees addresses. People usually write names or roles
# ("reset Bob's password", "unlock the account of Priya", "for my manager"), and
# acting on such a ticket would hit the *submitter's* account. These phrasings go
# to a human instead. Matching errs towards escalation: a false positive costs a
# person a glance; a false negative acts on the wrong account.

_TARGET = (
    r"(?:password|passcode|pin|account|login|log-?in|sign-?in|access|laptop|computer|"
    r"e-?mail|mailbox|mfa|2fa|credentials?|vpn|permissions?|leave|profile)"
)
_ROLE = (
    r"(?:colleague|co-?worker|teammate|team\s+member|manager|boss|employee|intern|"
    r"new\s+(?:hire|joiner|starter)|direct\s+report|contractor|assistant|friend|"
    r"wife|husband)"
)
_NAMED_TARGET = r"(?:password|passcode|account|login|log-?in|credentials|mailbox|laptop)"

# Words that look like an owner in "X's ..." but are not another person.
_NOT_A_PERSON: frozenset[str] = frozenset({
    "let", "it", "that", "what", "here", "there", "who", "where", "today", "tomorrow",
    "yesterday", "company", "team", "department", "org", "organisation", "organization",
    "office", "everyone", "everybody", "one", "year", "week", "month", "system", "app",
    "i", "my", "me",
})
# Capitalised words after "password for ..." that are products or dates, not people.
_NOT_A_NAME: frozenset[str] = frozenset({
    "adobe", "confluence", "docker", "excel", "github", "gitlab", "intellij", "jira",
    "notion", "outlook", "postman", "python", "salesforce", "slack", "tableau", "teams",
    "word", "zoom", "windows", "mac", "macos", "linux", "google", "gmail", "microsoft",
    "office", "azure", "aws", "okta", "workday", "vpn", "sap", "figma", "zendesk",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "the", "my", "our", "this", "that",
})

_POSSESSIVE = re.compile(rf"\b([a-z]+)['’]s\s+(?:[a-z-]+\s+)?{_TARGET}\b", re.I)
_PRONOUN_TARGET = re.compile(rf"\b(?:his|her|their)\s+(?:[a-z-]+\s+)?{_TARGET}\b", re.I)
_FOR_ROLE = re.compile(
    rf"\b(?:for|of)\s+(?:him|her|them|someone(?:\s+else)?|(?:(?:my|our|a|the|one\s+of\s+my)\s+)?{_ROLE}s?)\b(?!['’]s)",
    re.I,
)
_ON_BEHALF = re.compile(r"\bon\s+behalf\s+of\b|\bsomeone\s+else\b", re.I)
# Case-sensitive: a capitalised name right after "password for/of".
_FOR_NAME = re.compile(rf"(?i:\b{_NAMED_TARGET})\s+(?i:for|of)\s+([A-Z][a-z]+)\b")


def third_party_reference(text: str) -> str | None:
    """Return the phrase showing a ticket is about another person, or None.

    Catches requests that name someone without an email address: possessives
    ("Bob's password", "my colleague's account"), pronouns ("her login"),
    "for/of" a person or role ("the account of Priya", "for my manager") and
    "on behalf of". The submitter's own phrasing ("my manager's approval", "my
    team's shared drive", "password for Outlook") is not matched.

    Args:
        text: Ticket text (vision-extracted text when present).

    Returns:
        The matching phrase, or None if the request is about the submitter.
    """
    for m in _POSSESSIVE.finditer(text):
        if m.group(1).lower() not in _NOT_A_PERSON:
            return m.group(0)
    for pattern in (_PRONOUN_TARGET, _ON_BEHALF, _FOR_ROLE):
        hit = pattern.search(text)
        if hit:
            return hit.group(0)
    for m in _FOR_NAME.finditer(text):
        if m.group(1).lower() not in _NOT_A_NAME:
            return m.group(0)
    return None


# ── Known members of the organisation ────────────────────────────────────────

_WORD = re.compile(r"[^\W_](?:[\w'’-]|\.(?=\w))*|[,.;:!?()—–\n]")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SENTENCE_BREAK = frozenset(".;:!?()—–\n")
_PUNCTUATION = _SENTENCE_BREAK | {","}


def _norm(word: str) -> str:
    """Lower-case a word and drop a possessive ending and trailing punctuation."""
    word = word.lower().replace("’", "'").strip(".-'")
    return word[:-2] if word.endswith("'s") and word not in _WORDS else word


def _mentioned_member(text: str, requester: str, org_id: str | None) -> str | None:
    """Return the name of another member of the organisation that ``text`` mentions.

    Names are matched in any case. A name that is also an everyday word ("Will",
    "Grant") counts only when capitalised in mid-sentence or given as a full name.
    """
    if not org_id:
        return None
    from api import models  # here, not at the top: api.main imports the agents

    words = _WORD.findall(text)
    tokens = [_norm(w) for w in words]
    distinct = {t for t in tokens if len(t) > 1}
    domain = requester.lower().rpartition("@")[2]
    user = models.UserModel
    with models.SessionLocal() as db:
        rows = (
            db.query(user.email, user.first_name, user.last_name)
            .filter(user.org_id == org_id, or_(
                func.lower(user.first_name).in_(distinct),
                func.lower(user.last_name).in_(distinct),
                func.lower(user.email).in_({f"{t}@{domain}" for t in distinct}),
                func.lower(user.email) == requester.lower(),
            ))
            .all()
        )
    own = {p.lower() for e, *names in rows if e.lower() == requester.lower() for p in names if p}
    capitalised = {
        t for k, (w, t) in enumerate(zip(words, tokens, strict=True))
        if w[:1].isupper() and k > 0 and words[k - 1] not in _SENTENCE_BREAK
    }
    everyday = _WORDS | _NAMES_THAT_ARE_WORDS
    joined = f" {' '.join(tokens)} "
    for email, first, last in rows:
        if email.lower() == requester.lower():
            continue
        names = [n.lower() for n in (first, last) if n]
        if len(names) == 2 and f" {names[0]} {names[1]} " in joined:
            return f"{first} {last}"
        for name in [*names, email.lower().partition("@")[0]]:
            if name in distinct and name not in own and name not in _catalogue_words() and (
                name not in everyday or name in capitalised
            ):
                return name
    return None


def names_someone_else(text: str, requester: str, org_id: str | None) -> str | None:
    """Return the words that show ``text`` is about another person, or None.

    Checks other email addresses, phrasings like "her login" or "for my manager", and
    the names of the organisation's members.
    """
    for email in _EMAIL.findall(text):
        if email.lower() != requester.strip().lower():
            return email
    return third_party_reference(text) or _mentioned_member(text, requester, org_id)


# ── Ordinary words ───────────────────────────────────────────────────────────

# Words that cannot be a person in a request. Deliberately no roles ("analyst",
# "vendor") and no names. A word missing here only makes a ticket go to a human.
_WORDS: frozenset[str] = frozenset("""
a able about above accept accepted accepts access accidentally account accounts across active ad
after again ago allow allowed almost already also always am an and annual another any anymore
anything app application apps are around as asap ask asked asking asks at authentication authenticator
automatically available away back bad be because been before being bereavement best block blocked
book both browser but by call called calls can can't cannot change changed changing check chrome
clear click close code codes come company compromised computer connect connected connecting
connection corporate correct could couldn't credentials current currently cut day days deactivate
delete deleted desktop details device did didn't different directory disable disabled do does
doesn't doing domain don't done down due each earlier edge either email emails enable
end enter entered entering error even ever expire expired expires explorer fail
failed failing fails few fine finish first fix fixed folder following for forget forgot forgotten
found friday from full fully further get gets getting give given go going got grant granted had
half happened has hasn't have haven't having hello help here hey hi his how however i i'd i'll i'm
i've id if im immediately in incorrect incorrectly instead into invalid is isn't issue issues it
it's its itself ive job just keep keeps know laptop last later leave leaving let let's license
like link link locked locking lock lockout locks log logged logging login logon logs lose losing
lost lot machine mailbox main make making manage many matter maternity maybe me mean
message mfa might mine minute minutes missing mistake mobile monday month months more morning most
much must my myself name need needed needs network never new next no none nor not nothing
now number of off office often ok okay old on once one ones only open operating option or other
our out outside over own page parental part password passcode passwords past paternity pc permanently
permission permissions personal phone pin please portal possible previous previously print problem
problems profile properly provide put quickly quite read really reason receive received recent
recently recover regain regards rejected remember remote remotely remove removed renew repeatedly
replace request requested require required reset resets resetting restore return revoke right same
saturday save says screen second security see seem seems self sent service session set setup several
shared should show shows sick sign signed signing sign-in signin signon since single site so software
some something soon sorry sso start started starting stay still stolen stop stopped stopping stuck
submit such sunday support sure suspend system systems take taken temporarily temporary than thank
thanks that that's the their them then there these they thing things think this those though three
through thursday time times to today together told tomorrow tonight too took tool tools tried tries
trouble true try trying tuesday turn turned twice two type typed typing unable unauthorised
unauthorized under unfortunately unlock unpaid until unused up update updated upon urgent urgently
us use used username uses using usual vacation valid verification verify very via vpn wait
waiting want wanted was wasn't way we we'd we're we've wednesday week weekend weeks well were what
when whenever where whether which while who why wifi will windows with within without won't work
worked working works workspace workstation would write wrong yesterday yet you your holiday holidays
pto january february march april june july august september october november december
unexpectedly overnight accident sandbox log-in log-on locked-out half-day one-week two-week showing joined joining edit editor
contributor provision upcoming read-only reader viewer
""".split()) - {"his", "their", "them"}

# First or last names that are also everyday words, beyond those in _WORDS.
_NAMES_THAT_ARE_WORDS: frozenset[str] = frozenset("""
april art august autumn baker banks bell berry bill bishop black brown chance christian cook daisy
dawn dean drew faith field fields frank gene grace grant green guy hall hand harmony hill holiday
hope hunter ivy jack joy june king lane law long love major mark marsh mason may miles moon noble
page park pat penny pierce price ray rich rob rose ruby sky small snow stone sue summer swift
taylor victor violet ward west white wise wood woods young
""".split())

# What access or leave can be *for* without being a person.
_PURPOSES: frozenset[str] = frozenset("""
analysis analytics appointment audit business campaign christmas client compliance conference customer demo
deployment design development doctor easter emergency event exam family finance funeral holiday
honeymoon launch marketing medical meeting migration moving onboarding passing personal presentation project
purposes reasons release reporting reports research review sales school sprint surgery task testing training
travel trip wedding years
""".split())

_ACCOUNT_NOUNS = frozenset({
    "password", "passwords", "passcode", "pin", "account", "accounts", "login", "logon", "access",
    "credentials", "mfa", "permissions", "permission", "profile", "mailbox", "reset", "it",
})
_LEAVE_NOUNS = frozenset({"leave", "holiday", "holidays", "vacation", "pto", "off", "day", "days"})
_SELF_SIGNALS = _ACCOUNT_NOUNS | {"locked", "lockout", "log", "logged", "logging", "login", "sign"}
_SELF_WORDS = frozenset({
    "i", "i'm", "im", "i've", "ive", "i'd", "i'll", "my", "our", "we", "we're", "we've", "mine", "myself",
})
_ACCOUNT_VERBS = frozenset({
    "reset", "unlock", "lock", "disable", "delete", "deactivate", "suspend", "remove", "revoke",
    "change", "close", "block", "restore", "recover", "give", "grant", "add", "assign", "provide",
    "allow", "let", "cancel", "terminate", "erase",
})
_LEAVE_VERBS = frozenset({"book", "approve", "record", "request", "submit", "log", "add", "give"})
_SLOT_ENDS = _PUNCTUATION | {
    "and", "but", "because", "so", "as", "since", "that", "which", "when", "if", "please", "asap",
}

# Intents that act on the requester's own account or record.
_ACCOUNT_INTENTS = frozenset({
    "password_reset", "account_lock", "account_delete", "access_request", "access_revoke",
})


def _is_ordinary(token: str) -> bool:
    """True when a word is known not to name a person."""
    return (
        token in _PUNCTUATION or token in _WORDS or token in _catalogue_words()
        or token in _ACCOUNT_VERBS or any(c.isdigit() for c in token)
    )


def _slot_is_purpose(slot: list[str]) -> bool:
    """True for "a client project" or "the quarterly reconciliation": a reason, not a person."""
    return any(
        w in _PURPOSES or (slot[0] in ("a", "an", "the", "my", "our") and w.endswith(("ing", "tion", "ment")))
        for w in slot
    )


def _unknown_in_slots(tokens: list[str], nouns: frozenset[str], verbs: frozenset[str], purposes: bool) -> str | None:
    """Return the first unknown word in a position that says whose account or leave it is."""
    for k, token in enumerate(tokens):
        after = tokens[k + 1:k + 6]
        slot: list[str] = []
        if token in ("for", "of", "from") and k and tokens[k - 1] in nouns:
            for word in after:
                if word in _SLOT_ENDS:
                    break
                slot.append(word)
            if slot and purposes and token == "for" and _slot_is_purpose(slot):
                continue
        elif token in verbs:
            for word in after:
                if word in _SLOT_ENDS or word in nouns:
                    break
                slot.append(word)
        elif token in ("password", "account", "credentials", "mailbox") and k:
            slot = [tokens[k - 1]]
        elif len(token) > 3 and token[0].isdigit() and k and tokens[k - 1] == "account":
            return token  # "lock account 4521" is somebody's account number
        for word in slot:
            if not _is_ordinary(word):
                return word
    return None


def _is_about_requester(tokens: list[str]) -> bool:
    """True when an "I ..." or "my ..." phrase of ordinary words leads to the account."""
    for k, token in enumerate(tokens):
        if token == "me" and k and tokens[k - 1] in ("give", "grant", "add", "allow", "remove", "for", "from"):
            return True
        if token in _SELF_WORDS:
            for word in tokens[k + 1:k + 11]:
                if word in _SENTENCE_BREAK or not _is_ordinary(word):
                    break
                if word in _SELF_SIGNALS:
                    return True
    return False


def resolve_user(text: str, intent: str, requester: str, org_id: str | None) -> TargetUser:
    """Decide whose account a ticket is about.

    Args:
        text: Ticket text (with the screenshot description when there is one).
        intent: The classified intent.
        requester: The signed-in user's email or id, from the JWT.
        org_id: Organisation whose members are the known users.

    Returns:
        "self" only with positive evidence. "other" when someone else is named,
        "unclear" when that can't be excluded or the check itself failed.
    """
    try:
        other = names_someone_else(text, requester, org_id)
    except Exception as exc:
        log.exception("targets.member_lookup_failed", error=str(exc))
        return {"who": "unclear", "phrase": ""}
    if other:
        return {"who": "other", "phrase": other}

    if intent == "leave_approval":
        unknown = _unknown_in_slots(_tokens(text), _LEAVE_NOUNS, _LEAVE_VERBS, purposes=True)
        return {"who": "unclear" if unknown else "self", "phrase": unknown or ""}
    if intent not in _ACCOUNT_INTENTS:
        return {"who": "self", "phrase": ""}

    if intent in ("access_request", "access_revoke"):
        # The resource's own name ("the purple dashboard") is checked elsewhere.
        found = resolve_resources(text)
        for name in _named(text) or [*found["known"], *found["unknown"]]:
            text = re.sub(re.escape(name), "access", text, flags=re.IGNORECASE)
    tokens = _tokens(text)
    unknown = _unknown_in_slots(tokens, _ACCOUNT_NOUNS, _ACCOUNT_VERBS, purposes=intent == "access_request")
    if unknown is None and not _is_about_requester(tokens):
        # "Password reset please" is self-service; any unfamiliar word makes it unclear.
        unknown = next((t for t in tokens if not _is_ordinary(t)), None)
    return {"who": "unclear" if unknown else "self", "phrase": unknown or ""}


def _tokens(text: str) -> list[str]:
    """Split text into normalised words and punctuation marks ("my user account" → "my account")."""
    tokens = [w if w in _PUNCTUATION else _norm(w) for w in _WORD.findall(text)]
    return [t for k, t in enumerate(tokens) if not (t == "user" and k and tokens[k - 1] in ("my", "our"))]


# ── Resources ────────────────────────────────────────────────────────────────

# "access to the Finance shared drive for the Q3 audit" → "Finance shared drive"
RESOURCE_PHRASE: re.Pattern[str] = re.compile(
    r"\baccess\s+(?:to|on)\s+(?:the\s+|our\s+|my\s+|a\s+)?"
    r"(?P<r>[A-Za-z0-9][\w&.,'’\- ]{0,80}?)"
    r"(?=,?\s+(?:for|from|so|because|as|since|by|to|in\s+order|please|asap|today|tomorrow|anymore|"
    r"any\s+more|now|immediately)\b|\s*[;!?:()—–\n]|\s+-\s|\.(?:\s|$)|\s*$)",
    re.IGNORECASE,
)
_LEADING = re.compile(r"^(?:(?:access|to|the|our|my|your|a|an|both|also|team['’]s)\s+)+", re.IGNORECASE)
_GENERIC_SUFFIX = re.compile(
    r"\s+(?:account|app|application|system|tool|software|licen[cs]e|workspace|platform)$", re.IGNORECASE
)
# A list of resources ends where a new clause starts: "Zoom and install Slack", "Zoom, I left".
_CLAUSE_START = _SELF_WORDS | _ACCOUNT_VERBS | frozenset({
    "install", "book", "it", "it's", "they", "we", "he", "she", "you", "please", "thanks", "thank",
    "do", "be", "get", "also", "then", "which", "that", "this", "can", "could", "would", "not", "no", "is",
})
# Words before "... access" that are not part of a resource's name.
_NOT_RESOURCE = _SELF_WORDS | _ACCOUNT_VERBS | _PUNCTUATION | frozenset({
    "me", "us", "the", "a", "an", "to", "for", "of", "need", "want", "get", "have", "had", "has", "some",
    "any", "please", "with", "request", "requesting", "require", "you", "your", "can", "is", "was", "lost",
    "no", "longer", "use", "used", "new", "temporary", "read", "full", "existing", "current", "old",
    "this", "that", "more", "don't", "stop", "provision", "temporarily",
})


def _aliases() -> dict[str, str]:
    """Lower-case resource name or alias → catalogue name."""
    return {
        alias.lower(): name
        for name, others in get_settings().resource_catalog.items()
        for alias in (name, *others)
    }


def _catalogue_words() -> frozenset[str]:
    """Every word used in the catalogue's names."""
    return frozenset(w for alias in _aliases() for w in alias.split())


def _lookup(name: str) -> str | None:
    """Catalogue name for a whole phrase ("Jira account" → "Jira"), never a partial match."""
    aliases = _aliases()
    key = " ".join(name.lower().split())
    while key not in aliases and _GENERIC_SUFFIX.search(key):
        key = _GENERIC_SUFFIX.sub("", key)
    return aliases.get(key)


def _named(text: str) -> list[str]:
    """Resource names as written: "access to X, Y and Z", else "X access"."""
    phrases = [m.group("r") for m in RESOURCE_PHRASE.finditer(text)]
    if not phrases:
        words = _WORD.findall(text)
        for k, word in enumerate(words):
            if word.lower() != "access":
                continue
            start = k
            while start > 0 and k - start < 6 and words[start - 1].lower() not in _NOT_RESOURCE:
                start -= 1
            if start < k:
                phrases.append(" ".join(words[start:k]))
    names: list[str] = []
    for phrase in phrases:
        for part in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", phrase):
            name = _LEADING.sub("", part.strip()).strip(" .,-'")
            if not name or name.split()[0].lower() in _CLAUSE_START:
                break
            names.append(name)
    return names


def resolve_resources(text: str) -> TargetResources:
    """Match the resources a ticket names against the configured catalogue.

    "Jira and Confluence" is two resources. "&" does not split, because it is usually
    part of a name ("Research & Development wiki"). A name that isn't in the catalogue
    is returned under ``unknown``, never replaced by something similar.
    """
    known: list[str] = []
    unknown: list[str] = []
    names = _named(text)
    if names:
        for name in names:
            match = _lookup(name)
            target = known if match else unknown
            if (match or name) not in target:
                target.append(match or name)
        return {"known": known, "unknown": unknown}
    # No "access to ..." phrase ("Take me off Slack"): find catalogue names, longest first.
    rest = text.lower()
    found: list[tuple[int, str]] = []
    for alias, name in sorted(_aliases().items(), key=lambda kv: -len(kv[0])):
        for m in re.finditer(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", rest):
            found.append((m.start(), name))
            rest = rest[:m.start()] + "\0" * len(m.group()) + rest[m.end():]
    return {"known": list(dict.fromkeys(name for _, name in sorted(found))), "unknown": []}
