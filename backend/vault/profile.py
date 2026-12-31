"""Closed vocabulary. No free-form text crosses the durable evidence boundary."""

from datetime import datetime, timezone
from typing import Literal, get_args
from pydantic import BaseModel, ConfigDict, Field

MAX_EVENTS = 256
DEMO = "SS-2027-0042"
Category = Literal[
    "authority_impersonation",
    "family_emergency",
    "suspicious_payment",
    "urgency_threat",
    "secrecy",
    "credentials_otp",
    "remote_access",
]
Excerpt = Literal[
    "Please read me the six-digit verification code.", "Send the money now.", "Do not tell anyone.", "Read me the code."
]
ALLOWED_EXCERPTS = set(get_args(Excerpt))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Start(Strict):
    kind: Literal["start"] = "start"
    attestation: Literal["pass", "fail", "unknown"]


class Quote(Strict):
    category: Category
    turn: int = Field(ge=0)
    excerpt: Excerpt | None = None


class Assessment(Strict):
    kind: Literal["assessment"] = "assessment"
    state: Literal["SCREENING", "REVIEW", "CONTAINMENT", "APPROVED_TRANSFER", "AWAITING_APPROVAL", "MESSAGE_CLOSED"]
    turn: int = Field(ge=0)
    previous: int = Field(ge=0, le=100)
    risk: int = Field(ge=0, le=100)
    peak: int = Field(ge=0, le=100)
    reasons: list[Literal["stir", "voip", "name_mismatch"]] = Field(max_length=3)
    kinship: Literal["YES", "IMPOSTOR", "unknown"]
    role: Literal["user", "assistant"] | None = None
    excerpt: Excerpt | None = None
    quotes: list[Quote] = Field(max_length=32)


class Action(Strict):
    kind: Literal["action"] = "action"
    actor: Literal["guardian", "caregiver", "senior"]
    action: Literal["transfer", "contain", "whisper", "hangup"]
    outcome: Literal["authorized", "sent", "accepted", "unconfirmed"]
    template: Category | None = None


class Event(Strict):
    seq: int = Field(ge=1, le=MAX_EVENTS)
    at: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00$")
    data: Start | Assessment | Action = Field(discriminator="kind")


class Job(Strict):
    incident: str = Field(pattern=r"^([a-f0-9]{32}|SS-2027-0042)$")
    count: int = Field(ge=2, le=MAX_EVENTS)
    events: list[Event] = Field(min_length=2, max_length=MAX_EVENTS)

    def check(self):
        if self.count != len(self.events):
            raise ValueError("missing events")
        for index, event in enumerate(self.events, 1):
            # Sequence establishes order even when the host clock is corrected.
            datetime.fromisoformat(event.at)
            if event.seq != index or (event.data.kind == "start") != (index == 1):
                raise ValueError("invalid sequence")
            closed = isinstance(event.data, Assessment) and event.data.state == "MESSAGE_CLOSED"
            if closed != (index == self.count):
                raise ValueError("missing or premature closure")
        return self
