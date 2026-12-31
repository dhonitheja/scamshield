"""Deterministic call routing. Each transition commits atomically in Redis."""

import asyncio
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from enum import StrEnum

from redis.asyncio import Redis
from redis.exceptions import RedisError, WatchError

from . import transfer_guard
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
    voice_language: str = ""
    approval_generation: str = ""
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
    # Call-level score deltas that are not caller quotes (telephony, kinship), keyed by name. Code-set only.
    adjustments: dict[str, int] = field(default_factory=dict)
    kin_started: bool = False
    kin_reply: str | None = None  # "YES" | "IMPOSTOR": first authenticated reply wins
    kin_challenge: str | None = None  # "pass" | "fail": keypad safe word outcome
    kin_tries: int = 0
    kin_deadline: float | None = None  # unanswered keypad challenge fails after this time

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
KIN_WEIGHTS = {"impostor": 50, "challenge_failed": 25, "verified": -40}
SAFEWORD_TRIES = 2
SAFEWORD_KEY = "scamshield:safeword"
CONTAINMENT_MAX_SECONDS = 60  # neutral containment agent hard max (Phase 4); was the 600 s Rose budget
SAFEWORD_ITERATIONS = 200_000


def total_risk(s) -> int:
    return max(0, min(100, risk_score(s.evidence) + sum(s.adjustments.values())))


def reassess(s, pipe, token_key) -> None:
    """Re-score after a code-set adjustment. New risk revokes a pending approval, like a classifier result."""
    current = total_risk(s)
    increased = current > s.current_risk
    s.current_risk = current
    s.peak_risk = max(s.peak_risk, current)
    if s.state in (CallState.APPROVED_TRANSFER, CallState.MESSAGE_CLOSED):
        # A late kinship reply or keypad deadline must not un-bridge a transferred call (press 9 needs
        # APPROVED_TRANSFER) or reopen a closed one; risk is recorded, the state is left alone.
        pipe.delete(token_key)
        return
    if increased or s.state != CallState.AWAITING_APPROVAL:
        pipe.delete(token_key)
        s.state = s.risk_state()


def safeword_digest(salt: bytes, digits: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", digits.encode(), salt, SAFEWORD_ITERATIONS).hex()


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
    if os.getenv("REQUIRE_MANAGED_STATE") == "1":
        from redis.asyncio.retry import Retry
        from redis.backoff import NoBackoff

        # A lost response may already have committed. Never replay writes across promotion.
        return Redis.from_url(os.environ["REDIS_URL"], socket_connect_timeout=1, retry=Retry(NoBackoff(), 0))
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

    @staticmethod
    def _keys(call_sid):
        if not isinstance(call_sid, str) or not call_sid.strip():
            raise ValueError("Missing call SID")
        # Use distinct, same-slot keys regardless of punctuation in a call SID.
        tag = hashlib.sha256(call_sid.encode()).hexdigest()
        key = f"scamshield:{{{tag}}}:state"
        token_key = f"scamshield:{{{tag}}}:approval"
        return key, token_key

    async def transfer_active(self, call_sid: str, room_key: str) -> bool:
        """Read both bindings together without refreshing TTLs or contending with escalation."""
        key, _ = self._keys(call_sid)
        mapped, raw = await self.redis.mget(room_key, key)
        if isinstance(mapped, bytes):
            mapped = mapped.decode()
        return bool(raw and mapped == call_sid and json.loads(raw)["state"] == CallState.APPROVED_TRANSFER)

    async def _update(self, call_sid, transition, *, create=False, guards=()):
        key, token_key = self._keys(call_sid)
        for _ in range(MAX_WATCH_RETRIES):
            async with self.redis.pipeline(transaction=True) as pipe:
                try:
                    watched = [name for name, _ in guards]
                    await pipe.watch(key, token_key, *watched)
                    raw, digest, *observed = await pipe.mget(key, token_key, *watched)
                    if observed != [expected for _, expected in guards]:
                        raise ValueError("Media authorization changed")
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
        duration = (
            int(os.getenv("ROSE_DURATION_SECONDS", str(CONTAINMENT_MAX_SECONDS)))
            if duration_seconds is None
            else duration_seconds
        )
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
                deadline = min(now + duration, s.rose_started_at + CONTAINMENT_MAX_SECONDS)
                if deadline <= now:
                    raise ValueError("Rose time limit reached")
                s.rose_deadline = deadline
            elif not enabled:
                s.rose_deadline = None
            return s

        return await self._update(call_sid, change)

    async def attach(self, call_sid: str, relay_id: str, *, containment_only: bool = False) -> CallSnapshot:
        def attach_relay(s, digest, pipe, key):
            if containment_only and (s.state != CallState.CONTAINMENT or s.peak_risk < 70):
                raise ValueError("Containment required")
            if s.state in (CallState.MESSAGE_CLOSED, CallState.APPROVED_TRANSFER):
                raise ValueError("Call is closed")
            if s.relay_id is not None:
                # Supersede in-flight assessments and approvals on reconnection.
                s.turn_id += 1
            pipe.delete(key)
            s.state = s.risk_state()
            s.relay_id = relay_id
            return s

        return await self._update(call_sid, attach_relay, create=not containment_only)

    async def begin_turn(self, call_sid: str, *, relay_id: str | None = None, voice_language: str = "") -> int:
        def advance(s, digest, pipe, key):
            if s.state == CallState.MESSAGE_CLOSED or (relay_id is not None and relay_id != s.relay_id):
                raise ValueError("Relay is no longer active")
            if s.state == CallState.APPROVED_TRANSFER:
                raise TransferInFlight("Transfer in flight")
            s.turn_id += 1
            if voice_language:
                s.voice_language = voice_language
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
            return total_risk(s), new_risk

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

    async def adjust(self, call_sid: str, updates: dict[str, int]) -> CallSnapshot:
        """Set named signed score adjustments (e.g. STIR/SHAKEN). Callers pass code constants, never model output."""
        if not updates or any(type(v) is not int or not -100 <= v <= 100 for v in updates.values()):
            raise ValueError("Expected signed integer adjustments in [-100, 100]")

        def change(s, digest, pipe, key):
            if s.state != CallState.MESSAGE_CLOSED:
                s.adjustments.update(updates)
                reassess(s, pipe, key)
            return s

        return await self._update(call_sid, change, create=True)

    async def start_kinship(self, call_sid: str, *, challenge_seconds: float | None) -> bool:
        """Claim the one kinship check per call. A deadline arms the keypad challenge timeout."""

        def start(s, *_):
            if s.kin_started or s.state == CallState.MESSAGE_CLOSED:
                return False
            s.kin_started = True
            s.kin_deadline = time.time() + challenge_seconds if challenge_seconds else None
            return True

        return await self._update(call_sid, start)

    async def record_kinship(
        self, call_sid: str, *, reply: str | None = None, challenge: str | None = None
    ) -> CallSnapshot:
        """First reply and first challenge outcome win. No reply means unverified, never impostor."""
        if reply not in (None, "YES", "IMPOSTOR") or challenge not in (None, "pass", "fail"):
            raise ValueError("Unknown kinship outcome")

        def record(s, digest, pipe, key):
            if s.state == CallState.MESSAGE_CLOSED or not s.kin_started:
                return s
            s.kin_reply = s.kin_reply or reply
            s.kin_challenge = s.kin_challenge or challenge
            for name in KIN_WEIGHTS:
                s.adjustments.pop("kin_" + name, None)
            if s.kin_reply == "IMPOSTOR":
                s.adjustments["kin_impostor"] = KIN_WEIGHTS["impostor"]
            if s.kin_challenge == "fail":
                s.adjustments["kin_challenge_failed"] = KIN_WEIGHTS["challenge_failed"]
            if s.kin_reply == "YES" and s.kin_challenge == "pass":
                s.adjustments["kin_verified"] = KIN_WEIGHTS["verified"]
            reassess(s, pipe, key)
            return s

        return await self._update(call_sid, record)

    async def reserve_safeword_try(self, call_sid: str) -> int | None:
        """Atomically take one of SAFEWORD_TRIES before any hashing; None once they are used up or decided."""

        def reserve(s, *_):
            if not s.kin_started or s.kin_challenge is not None or s.kin_tries >= SAFEWORD_TRIES:
                return None
            s.kin_tries += 1
            return s.kin_tries

        return await self._update(call_sid, reserve)

    async def record_safeword_attempt(self, call_sid: str, ok: bool, tries: int) -> CallSnapshot:
        """Record the outcome of a try that reserve_safeword_try granted."""
        if ok:
            return await self.record_kinship(call_sid, challenge="pass")
        if tries >= SAFEWORD_TRIES:
            return await self.record_kinship(call_sid, challenge="fail")
        return await self.snapshot(call_sid)

    async def expire_kinship(self, call_sid: str) -> CallSnapshot | None:
        """Unanswered keypad challenge counts as failed once its deadline passes."""
        snapshot = await self.snapshot(call_sid)
        if snapshot.kin_deadline and snapshot.kin_challenge is None and time.time() >= snapshot.kin_deadline:
            return await self.record_kinship(call_sid, challenge="fail")
        return None

    async def set_safeword(self, digits: str) -> None:
        """Family sets a 6-12 digit keypad safe word. Only a salted PBKDF2 hash is stored."""
        if not isinstance(digits, str) or not re.fullmatch(r"[0-9]{6,12}", digits):
            raise ValueError("Safe word must be 6-12 digits")
        salt = secrets.token_bytes(16)
        digest = await asyncio.to_thread(safeword_digest, salt, digits)
        await self.redis.hset(SAFEWORD_KEY, mapping={"salt": salt.hex(), "digest": digest})  # type: ignore[misc]  # stubs: Awaitable | int

    async def safeword_configured(self) -> bool:
        return bool(await self.redis.exists(SAFEWORD_KEY))

    async def check_safeword(self, digits: str) -> bool:
        stored = await self.redis.hgetall(SAFEWORD_KEY)  # type: ignore[misc]  # stubs: Awaitable | dict
        if not stored or not isinstance(digits, str) or not re.fullmatch(r"[0-9]{1,12}", digits):
            return False
        get = lambda k: (stored.get(k) or stored.get(k.encode())).decode()  # noqa: E731
        candidate = await asyncio.to_thread(safeword_digest, bytes.fromhex(get("salt")), digits)
        return hmac.compare_digest(candidate, get("digest"))

    async def issue_approval(self, call_sid: str) -> str:
        """Issue the bearer secret for delivery via the trusted caregiver channel."""
        generation = await transfer_guard.generation(self.redis)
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
            s.approval_generation = generation
            return token

        return await self._update(call_sid, issue)

    async def approve_transfer(self, call_sid: str, token: str, *, authenticated: bool) -> bool:
        """Caller ID and allowlist membership confer no transfer authority."""
        if authenticated is not True or not isinstance(token, str) or not token:
            return False
        candidate = hashlib.sha256(token.encode()).hexdigest()
        generation = await transfer_guard.generation(self.redis)

        def redeem(s, digest, pipe, key):
            if (
                s.state != CallState.AWAITING_APPROVAL
                or s.approval_generation != generation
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

    async def check_dial(self, call_sid: str, *, reserve=False):
        if transfer_guard.enforced():
            snapshot = await self.snapshot(call_sid)
            if snapshot.state != CallState.APPROVED_TRANSFER:
                raise transfer_guard.Paused("Transfer no longer active")
            await transfer_guard.admit(self.redis, snapshot.approval_generation, reserve=reserve, sid=call_sid)

    async def cancel_transfer(self, call_sid: str) -> CallSnapshot:
        """Resume screening after the Twilio transfer update failed. The used credential stays consumed (ADR-014);
        the caregiver must issue a new one to retry."""

        def revert(s, *_):
            if s.state == CallState.APPROVED_TRANSFER:
                s.state = s.risk_state()
            return s

        return await self._update(call_sid, revert)

    async def escalate(self, call_sid: str, *, media_exit: tuple[str, str, bytes] | None = None) -> CallSnapshot:
        """The senior pressed 9 on a bridged call: the call becomes CONTAINMENT, permanently (peak 70).
        Valid only while bridged, so a repeated 9 or a stray request is refused (ValueError)."""

        def change(s, digest, pipe, key):
            if s.state != CallState.APPROVED_TRANSFER:
                raise ValueError("Call is not bridged")
            s.peak_risk = max(s.peak_risk, 70)
            s.current_risk = max(s.current_risk, 70)
            s.state = CallState.CONTAINMENT
            pipe.delete(key)
            if media_exit is not None:
                # Conference teardown can remove the room before Dial.action runs.
                pipe.set(f"{media_exit[0]}:exit:{call_sid}", "1", ex=60)
            return s

        if media_exit is None:
            return await self._update(call_sid, change)
        room_key, lease_key, owner = media_exit
        return await self._update(call_sid, change, guards=((room_key, call_sid.encode()), (lease_key, owner)))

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
            if relay_id is not None and s.state == CallState.APPROVED_TRANSFER:
                # The relay leaves because Twilio swapped in the <Dial>; the call is live and bridged, so press 9
                # (escalate) can still act. /twilio/status (external) or the state TTL closes it.
                s.relay_id = None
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
