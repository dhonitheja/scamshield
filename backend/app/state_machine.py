"""Deterministic call routing. Each transition commits atomically in Redis."""

import asyncio
import hashlib
import hmac
import json
import os
import random
import secrets
import time
from dataclasses import asdict, dataclass, field
from enum import StrEnum

from redis.asyncio import Redis
from redis.exceptions import RedisError, WatchError

from .classifier import Classification, risk_score, verify


class CallState(StrEnum):
    SCREENING = "SCREENING"
    REVIEW = "REVIEW"
    CONTAINMENT = "CONTAINMENT"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED_TRANSFER = "APPROVED_TRANSFER"
    MESSAGE_CLOSED = "MESSAGE_CLOSED"


@dataclass
class CallSnapshot:
    state: CallState = CallState.SCREENING
    current_risk: int = 0
    peak_risk: int = 0
    turn_id: int = 0
    assessed_turn: int = 0
    review_alert_claimed: bool = False
    urgent_alert_claimed: bool = False
    evidence: dict[str, int] = field(default_factory=dict)
    relay_id: str | None = None
    rose_started_at: float | None = None
    rose_deadline: float | None = None

    @property
    def rose_active(self) -> bool:
        return self.rose_deadline is not None

    def risk_state(self):
        if self.peak_risk >= 70:
            return CallState.CONTAINMENT
        if self.current_risk >= 40:
            return CallState.REVIEW
        return CallState.SCREENING


MAX_WATCH_RETRIES = 10
shared_redis: Redis | None = None  # set by main.lifespan; None outside the app (tests, scripts)


class StateContention(RedisError):
    """WATCH lost MAX_WATCH_RETRIES times; nothing was committed."""


class TransferInFlight(ValueError):
    """begin_turn refused because the call is APPROVED_TRANSFER, decided inside the same transaction."""


def call_state_ttl() -> int:
    value = int(os.getenv("CALL_STATE_TTL_SECONDS", "86400"))
    if value <= 600:  # must outlive the 600 s Rose budget (ADR-008)
        raise ValueError("CALL_STATE_TTL_SECONDS must exceed 600")
    return value


CALL_STATE_TTL_SECONDS = call_state_ttl()


def connect() -> Redis:
    return Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))


class CallStateMachine:
    def __init__(self, redis_client: Redis, *, token_ttl: int = 120, owns_client: bool = True):
        if type(token_ttl) is not int or not 1 <= token_ttl <= 300:
            raise ValueError("Approval TTL must be 1-300 seconds")
        self.redis = redis_client
        self.token_ttl = token_ttl
        self.owns_client = owns_client

    @classmethod
    def from_env(cls):
        # Never close the lifespan's shared client per request: aclose kills in-use pool connections.
        return cls(shared_redis, owns_client=False) if shared_redis is not None else cls(connect())

    async def aclose(self):
        if self.owns_client:
            await self.redis.aclose()

    async def _update(self, call_sid, transition, *, create=False):
        if not isinstance(call_sid, str) or not call_sid.strip():
            raise ValueError("Missing call SID")
        # Use distinct, same-slot keys regardless of punctuation in a call SID.
        tag = hashlib.sha256(call_sid.encode()).hexdigest()
        key = f"scamshield:{{{tag}}}:state"
        token_key = f"scamshield:{{{tag}}}:approval"
        for _ in range(MAX_WATCH_RETRIES):
            async with self.redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(key, token_key)
                    raw, digest = await pipe.mget(key, token_key)
                    if raw is None and not create:
                        raise KeyError("Unknown call SID")
                    snapshot = CallSnapshot(**json.loads(raw)) if raw else CallSnapshot()
                    snapshot.state = CallState(snapshot.state)
                    # Redis expires the credential even when no worker is connected.
                    if snapshot.state == CallState.AWAITING_APPROVAL and digest is None:
                        snapshot.state = snapshot.risk_state()
                    pipe.multi()
                    result = transition(snapshot, digest, pipe, token_key)
                    pipe.set(key, json.dumps(asdict(snapshot)), ex=CALL_STATE_TTL_SECONDS)
                    await pipe.execute()
                    return result
                except WatchError:
                    # ponytail: flat jitter; exponential backoff if contention is ever real
                    await asyncio.sleep(random.uniform(0, 0.01))
        raise StateContention("call state contended")

    async def start(self, call_sid: str) -> CallSnapshot:
        """Idempotent setup, including reconnects and duplicate setup messages."""
        return await self._update(call_sid, lambda snapshot, *_: snapshot, create=True)

    async def snapshot(self, call_sid: str) -> CallSnapshot:
        return await self._update(call_sid, lambda s, *_: s)

    async def set_rose(self, call_sid: str, *, enabled: bool, duration_seconds: int | None = None):
        duration = int(os.getenv("ROSE_DURATION_SECONDS", "120")) if duration_seconds is None else duration_seconds
        if type(duration) is not int or duration < 1:
            raise ValueError("Invalid Rose duration")

        def change(s, *_):
            now = time.time()
            if s.state != CallState.CONTAINMENT or not s.relay_id:
                raise ValueError("Rose requires an active containment call")
            if s.rose_active and now >= s.rose_deadline:
                raise ValueError("Rose expired")
            if enabled and not s.rose_active:
                if s.rose_started_at is None:
                    s.rose_started_at = now
                deadline = min(now + duration, s.rose_started_at + 600)
                if deadline <= now:
                    raise ValueError("Rose time limit reached")
                s.rose_deadline = deadline
            elif not enabled:
                s.rose_deadline = None
            return s

        return await self._update(call_sid, change)

    async def attach(self, call_sid: str, relay_id: str) -> CallSnapshot:
        def attach_relay(s, digest, pipe, key):
            if s.state in (CallState.MESSAGE_CLOSED, CallState.APPROVED_TRANSFER):
                raise ValueError("Call is closed")
            if s.relay_id is not None:
                # Supersede in-flight assessments and approvals on reconnection.
                s.turn_id += 1
            pipe.delete(key)
            s.state = s.risk_state()
            s.relay_id = relay_id
            return s

        return await self._update(call_sid, attach_relay, create=True)

    async def begin_turn(self, call_sid: str, *, relay_id: str | None = None) -> int:
        def advance(s, digest, pipe, key):
            if s.state == CallState.MESSAGE_CLOSED or (relay_id is not None and relay_id != s.relay_id):
                raise ValueError("Relay is no longer active")
            if s.state == CallState.APPROVED_TRANSFER:
                raise TransferInFlight("Transfer in flight")
            s.turn_id += 1
            return s.turn_id

        return await self._update(call_sid, advance)

    async def apply_risk(
        self, call_sid: str, turn_id: int, current_risk: int, *, new_risk: bool = False
    ) -> CallSnapshot | None:
        if type(current_risk) is not int or not 0 <= current_risk <= 100:
            raise ValueError("Expected a verified risk score in [0, 100]")

        return await self._apply(call_sid, turn_id, lambda s: (current_risk, new_risk))

    async def apply_classification(
        self, call_sid: str, result: Classification, caller_turns: dict[int, str]
    ) -> CallSnapshot | None:
        turns = caller_turns.copy()
        verified = verify(result, result.turn_id, turns)

        def evaluate(s):
            # Keep categories verified before this transcript window (e.g. on reconnect).
            evidence = {kind: tid for kind, tid in s.evidence.items() if tid not in turns}
            for signal in verified.signals:
                kind = signal.category.value
                evidence[kind] = max(evidence.get(kind, 0), signal.turn_id)
            new_risk = any(tid > s.evidence.get(kind, 0) for kind, tid in evidence.items())
            s.evidence = evidence
            return risk_score(evidence), new_risk

        return await self._apply(call_sid, result.turn_id, evaluate)

    async def _apply(self, call_sid, turn_id, evaluate):
        def apply(s, digest, pipe, key):
            if (
                type(turn_id) is not int
                or turn_id != s.turn_id
                or turn_id <= s.assessed_turn
                or s.state == CallState.MESSAGE_CLOSED
            ):
                return None
            current_risk, new_risk = evaluate(s)
            increased = current_risk > s.current_risk
            s.assessed_turn = turn_id
            s.current_risk = current_risk
            s.peak_risk = max(s.peak_risk, current_risk)
            if new_risk or increased or s.state != CallState.AWAITING_APPROVAL:
                pipe.delete(key)
                s.state = s.risk_state()
            return s

        return await self._update(call_sid, apply)

    async def issue_approval(self, call_sid: str) -> str:
        """Issue the bearer secret for delivery via the trusted caregiver channel."""
        token = secrets.token_urlsafe(32)

        def issue(s, digest, pipe, key):
            if (
                s.peak_risk >= 70
                or s.turn_id != s.assessed_turn
                or not s.assessed_turn
                or s.state in (CallState.MESSAGE_CLOSED, CallState.APPROVED_TRANSFER)
            ):
                raise ValueError("Call is ineligible for approval")
            pipe.set(key, hashlib.sha256(token.encode()).hexdigest(), ex=self.token_ttl)
            s.state = CallState.AWAITING_APPROVAL
            return token

        return await self._update(call_sid, issue)

    async def approve_transfer(self, call_sid: str, token: str, *, authenticated: bool) -> bool:
        """Caller ID and allowlist membership confer no transfer authority."""
        if authenticated is not True or not isinstance(token, str) or not token:
            return False
        candidate = hashlib.sha256(token.encode()).hexdigest()

        def redeem(s, digest, pipe, key):
            if (
                s.state != CallState.AWAITING_APPROVAL
                or s.assessed_turn != s.turn_id
                or s.peak_risk >= 70
                or digest is None
            ):
                return False
            stored = digest.decode() if isinstance(digest, bytes) else digest
            if not hmac.compare_digest(candidate, stored):
                return False
            pipe.delete(key)
            s.state = CallState.APPROVED_TRANSFER
            return True

        return await self._update(call_sid, redeem)

    async def cancel_transfer(self, call_sid: str) -> CallSnapshot:
        """Resume screening after the Twilio transfer update failed. The used credential stays consumed (ADR-014);
        the caregiver must issue a new one to retry."""

        def revert(s, *_):
            if s.state == CallState.APPROVED_TRANSFER:
                s.state = s.risk_state()
            return s

        return await self._update(call_sid, revert)

    async def claim_alert(self, call_sid: str, band: str) -> bool:
        """Reserve at most one Review and one Urgent notification per call."""
        if band not in ("Review", "Urgent"):
            raise ValueError("Unknown alert band")

        def claim(s, *_):
            if s.state == CallState.MESSAGE_CLOSED:
                return False
            if band == "Review" and 40 <= s.current_risk < 70 and s.peak_risk < 70 and not s.review_alert_claimed:
                s.review_alert_claimed = True
                return True
            if band == "Urgent" and s.peak_risk >= 70 and not s.urgent_alert_claimed:
                s.urgent_alert_claimed = True
                return True
            return False

        return await self._update(call_sid, claim)

    async def release_alert(self, call_sid: str, band: str) -> None:
        """Undo claim_alert after a send that failed before Twilio accepted it (ADR-014)."""
        if band not in ("Review", "Urgent"):
            raise ValueError("Unknown alert band")

        def release(s, *_):
            if s.state != CallState.MESSAGE_CLOSED:
                if band == "Review":
                    s.review_alert_claimed = False
                else:
                    s.urgent_alert_claimed = False

        await self._update(call_sid, release)

    async def close_message(
        self, call_sid: str, *, relay_id: str | None = None, unless_rose: bool = False, external: bool = False
    ) -> CallSnapshot | None:
        """`external=True`: Twilio reported the call over; returns None if it was already closed."""

        def close(s, digest, pipe, key):
            if relay_id is not None and s.relay_id != relay_id:
                return s
            # Checked inside the transaction so a caregiver turning Rose on wins the race.
            if unless_rose and s.rose_active and time.time() < s.rose_deadline:
                return s
            if external:
                if s.state == CallState.MESSAGE_CLOSED:
                    return None  # already closed: whoever closed it owns the dashboard event
                s.relay_id = None  # live relay exits on its next poll; its finally then skips publishing
            pipe.delete(key)
            s.state = CallState.MESSAGE_CLOSED
            s.rose_deadline = None
            return s

        return await self._update(call_sid, close)
