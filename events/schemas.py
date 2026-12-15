"""Messages on the queue (API.md §6.1, §6.2). Payloads hold IDs and masked text, never secrets."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

INTAKE_STREAM: str = "nd:intake"
RUNS_STREAM: str = "nd:runs"
DLQ_STREAM: str = "nd:dlq"


class Message(BaseModel):
    """Base of every message. An unknown field is an error, so a wrong message fails instead of half-working."""

    model_config = ConfigDict(extra="forbid")

    SCHEMA: ClassVar[str] = ""

    def to_json(self) -> dict[str, Any]:
        """Return the JSON form that is stored and published, with the schema's name and version."""
        return {"schema": self.SCHEMA, **self.model_dump(mode="json")}

    @classmethod
    def parse(cls, payload: dict[str, Any]) -> Self:
        """Read a published payload. Raises ``ValueError`` for another schema or a wrong field."""
        if payload.get("schema") != cls.SCHEMA:
            raise ValueError(f"expected {cls.SCHEMA}")
        return cls.model_validate({k: v for k, v in payload.items() if k != "schema"})


class Source(Message):
    """The channel an event came through."""

    type: Literal["portal", "api", "alert", "a2a"]
    id: str | None = None


class Requester(Message):
    """Who asked, taken from the token, key or source; never from the text."""

    type: Literal["user", "integration"]
    id: str


class IntakeEvent(Message):
    """What every channel produces first [C8]."""

    SCHEMA = "neuradesk.intake/1"

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    org_id: str | None
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: Source
    external_id: str = Field(min_length=1, max_length=255)
    requester: Requester
    kind_hint: Literal["question", "request", "incident"] | None = None
    text: str
    attachments: list[str] = []
    alert: dict[str, Any] | None = None  # its own schema comes with the alert webhook (B8)
    ticket_id: str
    traceparent: str | None = None


class RunCommand(Message):
    """Start or resume work on a ticket."""

    SCHEMA = "neuradesk.run/1"

    command: Literal["start", "resume", "cancel"]
    run_id: str | None = None
    ticket_id: str
    org_id: str | None
    reason: Literal[
        "new_ticket", "requester_answered", "confirmed", "approved", "declined", "analyst_resume",
        "lease_expired", "expired", "dlq_retry",
    ]
    ref: dict[str, str] = {}
    traceparent: str | None = None
    attempt: int = 1
    # Set only when a dead-lettered message is retried: the key of the original message.
    idempotency_key: str | None = None


class DeadLetter(Message):
    """A message that was given up on, with enough to retry it (API.md §6.2)."""

    SCHEMA = "neuradesk.dead_letter/1"

    original_stream: str
    original_id: str
    key: str
    payload: dict[str, Any]
    org_id: str | None
    ticket_id: str | None
    error_code: Literal["too_many_deliveries", "malformed_message"]
    error: str
    deliveries: int
    failed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    traceparent: str | None = None
