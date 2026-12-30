"""Per-connection ConversationRelay screening loop."""

import asyncio
import logging
import os
import re
import secrets
import time
import unicodedata
from uuid import uuid4
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import dataclass, field

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from . import ai_guard, languages
from .classifier import anthropic_client, classify_turn
from .events import publish_call
from .logging_setup import call_ref
from .personas import GREETING, ROSE_PROMPT, SCREENER_PROMPT
from .twilio_webhooks import (
    caller_name_digests,
    line_type_for,
    name_digest,
    name_tokens,
    notify_risk,
    start_kinship_check,
    stir_adjustment,
    twilio_call,
    update_call,
)
from .security import redact, valid_ws_signature
from .state_machine import KIN_WEIGHTS, CallState, CallStateMachine, TransferInFlight

router = APIRouter()
log = logging.getLogger(__name__)
SILENCE_SECONDS = 15
TRANSFER_GRACE_SECONDS = 10  # > Twilio REST timeout (4 s): caller turns are skipped while a transfer is in flight
RESPONSE_SECONDS = 12
CONTROL_POLL_SECONDS = 0.25
MAX_PROMPT_CHARS = 1000  # ~70 s of continuous speech; bounds stored turn, SSE, SMS quote and LLM input
MAX_CALLER_TURNS = 20  # classifier input <= 20 x 1000 chars stays inside RESPONSE_SECONDS; evidence persists in state
MAX_HISTORY_MESSAGES = 40  # 2 x MAX_CALLER_TURNS: one user turn plus one reply per kept turn


def clean_prompt(prompt: str) -> str:
    """Redact, then cap. The raw pre-slice bounds regex work; dropping the token cut at its
    end keeps a split email/ID from slipping past redact() into the stored turn. Collapse whitespace
    first so a digit group split by a double space, tab or newline is still one run for redact()."""
    raw = prompt[: 2 * MAX_PROMPT_CHARS]
    if len(prompt) > len(raw) and not raw[-1].isspace():
        parts = raw.rsplit(None, 1)
        raw = parts[0] if len(parts) == 2 else ""
    return redact(" ".join(raw.split()))[:MAX_PROMPT_CHARS]


def disconnect_delay() -> int:
    value = int(os.getenv("DISCONNECT_DELAY_SECONDS", "45"))
    if not 5 <= value <= 300:
        raise ValueError("DISCONNECT_DELAY_SECONDS must be 5-300")
    return value


DISCONNECT_DELAY_SECONDS = disconnect_delay()
# Hard bound on close latency: requests' timeout is per connect/read, not total.
# TWILIO_TIMEOUT_SECONDS (4) only guarantees the abandoned send thread ends (ADR-014).
ALERT_WAIT_SECONDS = 5
REPROMPT = "Hello? Are you still there? Whenever you're ready, tell me what your call is about."
FALLBACK = "Sorry, I missed that. Could you say it one more time?"
CLARIFY = "I'm sorry, I can't pass that along just yet. How do you know the resident, and is there another way we could confirm this?"
CONTAIN = "I'm sorry, the person you're trying to reach isn't available right now. Goodbye."
SAFEWORD = "To confirm who you are, please type the family safe word on your keypad, then press pound."
# Liveness (Phase 5): a fresh phrase a recording or a slow voice-clone pipeline can't have ready. No number words,
# so redact() never masks the answer.
LIVENESS_WORDS = (
    "apple river candle garden pencil orange blanket window tiger silver rocket meadow basket lemon harbor "
    "violet copper marble falcon pepper saddle cactus velvet walnut lantern maple puzzle ribbon tulip anchor"
).split()
LIVENESS_SECONDS = 20
LIVENESS = True  # tests that predate Phase 5 switch it off (tests/conftest.py); production always asks
History = list[dict[str, str]]
# Caller-name signal (FR-016.4): only explicit self-introductions. A bare "this is X" would read "this is urgent".
CLAIM_RE = re.compile(
    r"\bmy name(?:'s| is) ((?:[^\W\d_]+ ?){1,2})|\bthis is ((?:[^\W\d_]+ ){1,2})(?:calling|speaking)\b", re.I
)
CLAIM_SKIP = frozenset("and im from with the here your calling speaking just um uh".split())
NAME_MISMATCH = 10


def claimed_name(text: str) -> set[str]:
    match = CLAIM_RE.search(text)
    return name_tokens(match.group(1) or match.group(2)) - CLAIM_SKIP if match else set()


def new_phrase() -> str:
    return " ".join(secrets.choice(LIVENESS_WORDS) for _ in range(3))


def liveness_passed(phrase: str, answer: str, elapsed: float) -> bool:
    """Phrase words must appear in order in the answer, in time. Extra words ("sure, apple...") are fine."""

    def words(text):
        normalized = unicodedata.normalize("NFC", text.casefold())
        return "".join(c if unicodedata.category(c)[0] in "LM" else " " for c in normalized).split()

    spoken = iter(words(answer))
    expected = words(phrase)
    return bool(expected) and elapsed <= LIVENESS_SECONDS and all(word in spoken for word in expected)


async def stream_reply(history: History, *, system=SCREENER_PROMPT) -> AsyncIterator[str]:
    # Anthropic conversations start with the first caller turn, after the greeting.
    first_user = next(i for i, turn in enumerate(history) if turn["role"] == "user")
    async with anthropic_client().messages.stream(
        model=os.environ["ANTHROPIC_MODEL"],
        max_tokens=120,
        system=system,
        messages=history[first_user:],  # type: ignore[arg-type]  # role/content dicts are MessageParam at runtime
    ) as response:
        async for token in response.text_stream:
            if token:
                yield token


@dataclass
class Conversation:
    language: str = field(default_factory=lambda: languages.selected("VOICE_LANGUAGE"))

    def line(self, key, english):
        return languages.line(self.language, key, english)

    history: History = field(default_factory=list)
    playback: dict[str, str] | None = None
    safeword_asked: bool = False
    live_phrase: str | None = None  # asked once per call; cleared to "" once answered
    live_asked_at: float = 0.0
    name_checked: bool = False  # one paid caller-name Lookup per call at most

    def begin_speech(self) -> None:
        self.playback = {"role": "assistant", "content": ""}
        self.history.append(self.playback)

    def interrupt(self, spoken: str) -> None:
        if self.playback is not None:
            if self.live_phrase and self.live_phrase in self.playback["content"] and self.live_phrase not in spoken:
                self.live_phrase = None  # caller talked over the phrase before hearing it: ask again, no penalty
            self.playback["content"] = spoken
            if not spoken:
                self.history.pop()
            self.playback = None

    def trim(self) -> None:
        # Oldest first, only past the cap; then restore a user turn first (Anthropic requires it).
        overflow = len(self.history) - MAX_HISTORY_MESSAGES
        if overflow > 0:
            del self.history[:overflow]
            while self.history[0]["role"] != "user":
                del self.history[0]

    async def speak(self, ws: WebSocket, token: str, last: bool) -> None:
        assert self.playback is not None
        self.playback["content"] += token
        await ws.send_json({"type": "text", "token": token, "last": last, **languages.voice(self.language)})

    async def answer(self, ws: WebSocket, context: History, *, rose=False) -> None:
        try:
            async with asyncio.timeout(RESPONSE_SECONDS):
                system = ROSE_PROMPT if rose else SCREENER_PROMPT
                if self.language != "en" or languages.auto():
                    system += f" Speak only in {languages.LOCALES[self.language]}, using native script. Keep all safety rules."
                stream = (
                    stream_reply(context, system=system) if rose or system != SCREENER_PROMPT else stream_reply(context)
                )
                async with aclosing(stream) as tokens:  # type: ignore[type-var]  # stream_reply is an async generator
                    async for token in tokens:
                        await self.speak(ws, token, last=False)
        except WebSocketDisconnect:
            raise
        except Exception:
            # Close the current talk cycle even when the provider stalls mid-sentence.
            await self.speak(ws, " " + self.line("fallback", FALLBACK), last=True)
            return
        await self.speak(ws, "" if self.playback["content"] else self.line("fallback", FALLBACK), last=True)  # type: ignore[index]

    async def screened_answer(self, ws, context, assessment):
        # Barge-in interrupts playback without cancelling verification of the caller turn.
        snapshot = await asyncio.shield(assessment)
        if snapshot is None:
            await self.speak(ws, self.line("fallback", FALLBACK), last=True)
        elif snapshot.rose_active:
            await self.answer(ws, context, rose=True)
        elif snapshot.state == CallState.CONTAINMENT:
            await self.speak(ws, self.line("contain", CONTAIN), last=True)
        elif snapshot.kin_deadline and snapshot.kin_challenge is None and not self.safeword_asked:
            self.safeword_asked = True  # fixed line: the digits are never spoken to or seen by the model
            await self.speak(ws, self.line("safe", SAFEWORD), last=True)
        elif in_review(snapshot) and self.live_phrase is None and LIVENESS:
            self.live_phrase = new_phrase() if self.language == "en" else languages.challenge(self.language)
            self.live_asked_at = time.monotonic()
            prefix = self.line("repeat", "Before I go on, please repeat these words")
            await self.speak(ws, f"{prefix}: {self.live_phrase}.", last=True)
        elif in_review(snapshot):
            await self.speak(ws, self.line("clarify", CLARIFY), last=True)
        else:
            await self.answer(ws, context)


def in_review(snapshot) -> bool:
    """Review band. The Review SMS issues an approval token, which moves the call to AWAITING_APPROVAL; risk 40+
    still means fixed lines and the liveness phrase, not the open screener. A low-risk call the caregiver is
    approving from the dashboard keeps normal screener replies."""
    return snapshot.state == CallState.REVIEW or (
        snapshot.state == CallState.AWAITING_APPROVAL and snapshot.current_risk >= 40
    )


async def deliver_alert(machine, sid, snapshot, signals):
    try:
        await notify_risk(machine, sid, snapshot, signals)
    except Exception as exc:
        log.error("event=alert_failed error_class=%s", type(exc).__name__)


def track(alerts, coro):
    task = asyncio.create_task(coro)
    alerts.add(task)
    task.add_done_callback(alerts.discard)


async def kinship_check(machine, sid):
    try:
        await start_kinship_check(machine, sid)
    except Exception as exc:
        log.error("event=kinship_failed error_class=%s", type(exc).__name__)


async def telephony_signals(machine, sid, stir, caller, alerts):
    """STIR/SHAKEN and Lookup add to the score and never block a call by themselves."""
    try:
        updates = {"stir": stir_adjustment(stir)} if stir_adjustment(stir) else {}
        if os.getenv("LOOKUP_ENABLED") == "1" and isinstance(caller, str) and caller.startswith("+"):
            try:
                if await line_type_for(machine, caller) == "nonFixedVoip":
                    updates["voip"] = 10
            except Exception:
                pass  # twilio_call already logged the error class; Lookup is best effort
        if updates:
            snapshot = await machine.adjust(sid, updates)
            await publish_call(machine, sid, snapshot)
            track(alerts, deliver_alert(machine, sid, snapshot, []))
    except Exception as exc:
        log.warning("event=telephony_failed error_class=%s", type(exc).__name__)


async def name_signal(machine, sid, caller, claim, alerts):
    """+10 when the CNAM has a personal name sharing no word with the name the caller gave. No CNAM data adds 0."""
    try:
        known = await caller_name_digests(machine, caller)
        if known and not {name_digest(token) for token in claim} & set(known):
            snapshot = await machine.adjust(sid, {"name_mismatch": NAME_MISMATCH})
            await publish_call(machine, sid, snapshot)
            track(alerts, deliver_alert(machine, sid, snapshot, []))
    except Exception as exc:
        log.warning("event=name_signal_failed error_class=%s", type(exc).__name__)


async def safeword_attempt(machine, sid, digits, alerts):
    tries = await machine.reserve_safeword_try(sid)  # counted before the hash, so rapid '#' gets no extra guesses
    if tries is None:
        return
    snapshot = await machine.record_safeword_attempt(sid, await machine.check_safeword(digits), tries)
    await publish_call(machine, sid, snapshot)
    track(alerts, deliver_alert(machine, sid, snapshot, []))


async def assess(machine, sid, turn_id, turns, alerts):
    try:
        async with asyncio.timeout(RESPONSE_SECONDS):
            verified = await ai_guard.classify(machine.redis, classify_turn, turn_id, turns)
            snapshot = await machine.apply_classification(sid, verified, turns)
            if snapshot is not None:
                await publish_call(machine, sid, snapshot, evidence=verified.signals)
                track(alerts, deliver_alert(machine, sid, snapshot, verified.signals))
                if "family_emergency" in snapshot.evidence and snapshot.peak_risk < 70:
                    track(alerts, kinship_check(machine, sid))
            return snapshot
    except Exception as exc:
        log.warning("event=assessment_failed call_ref=%s error_class=%s", call_ref(sid), type(exc).__name__)
        if ai_guard.enabled():
            track(alerts, ai_guard.notify(machine.redis))
        # Leave the turn unassessed, so even a previously issued token cannot be used.
        return None


async def cancel(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def end_call(ws, machine, sid, relay_id, alerts, reply, *, reason) -> bool:
    # asyncio.wait never cancels: an in-flight SMS whose claim is spent must still go out.
    if alerts:
        await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)
    closed = await machine.close_message(sid, relay_id=relay_id, unless_rose=(reason == "disconnect"))
    if closed.state != CallState.MESSAGE_CLOSED or closed.relay_id != relay_id:
        return False
    log.info("event=call_closed call_ref=%s reason=%s", call_ref(sid), reason)
    try:
        # A reply that already died (e.g. WebSocketDisconnect) must not skip update_call.
        with suppress(Exception):
            await cancel(reply)
        with suppress(Exception):
            await ws.send_json({"type": "end"})
        try:
            await twilio_call(update_call, sid, status="completed", attempts=2)
        except Exception as exc:
            # Twilio errors can echo phone numbers: log the class only, never the message or SID.
            log.error("event=end_call_failed reason=%s error_class=%s", reason, type(exc).__name__)
    finally:
        with suppress(RuntimeError):
            await ws.close()
    return True


@router.websocket("/ws/relay")
async def relay(ws: WebSocket) -> None:
    if not valid_ws_signature(ws):
        log.warning("event=signature_rejected channel=ws")
        await ws.close(code=1008)
        return
    await ws.accept()
    session = Conversation()
    reader = reply = None
    machine = assessment = None
    attached = ended = False
    relay_id = uuid4().hex
    caller_turns = {}
    alerts: set[asyncio.Task] = set()
    disconnect_deadline = None
    try:
        setup = await asyncio.wait_for(ws.receive_json(), SILENCE_SECONDS)
        if not isinstance(setup, dict) or setup.get("type") != "setup" or not setup.get("callSid"):
            await ws.close(code=1008)
            return
        sid = setup["callSid"]
        machine = CallStateMachine.from_env()
        params = setup.get("customParameters")
        handoff = isinstance(params, dict) and params.get("handoff") == "containment"
        snapshot = await machine.attach(sid, relay_id, containment_only=handoff)
        attached = True
        log.info("event=call_attached call_ref=%s", call_ref(sid))
        stir = params.get("stir", "") if isinstance(params, dict) else ""
        caller = setup.get("from")
        contained = snapshot.state == CallState.CONTAINMENT
        if contained:
            log.info("event=containment_relay_attached call_ref=%s", call_ref(sid))
        else:
            track(alerts, telephony_signals(machine, sid, stir if isinstance(stir, str) else "", caller, alerts))
        dtmf = ""
        session.begin_speech()
        session.language = languages.detected(snapshot.voice_language, session.language)
        opening = session.line("contain", CONTAIN) if contained else session.line("greeting", GREETING)
        await session.speak(ws, opening, last=True)
        if handoff:
            log.info("event=containment_opening_sent call_ref=%s", call_ref(sid))
        await publish_call(machine, sid, snapshot, transcript={"role": "assistant", "text": opening})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SILENCE_SECONDS
        control_at = loop.time() + CONTROL_POLL_SECONDS
        reprompted = False
        transfer_since: float | None = None
        while True:
            transfer_due = transfer_since is not None and loop.time() - transfer_since >= TRANSFER_GRACE_SECONDS
            if (
                transfer_due
                or loop.time() >= control_at
                or (snapshot.rose_active and time.time() >= snapshot.rose_deadline)
            ):
                prior_rose = snapshot.rose_active
                snapshot = await machine.snapshot(sid)
                if snapshot.state != CallState.APPROVED_TRANSFER:
                    transfer_since = None  # a later transfer gets its own grace period
                elif transfer_since is None:
                    transfer_since = loop.time()
                if snapshot.kin_deadline and snapshot.kin_challenge is None and time.time() >= snapshot.kin_deadline:
                    snapshot = await machine.expire_kinship(sid) or snapshot
                    track(alerts, deliver_alert(machine, sid, snapshot, []))
                if snapshot.relay_id != relay_id or snapshot.state == CallState.MESSAGE_CLOSED:
                    ended = True  # closed elsewhere (hangup_call logs it) or superseded
                    await ws.close()
                    return
                if transfer_since is not None and loop.time() - transfer_since >= TRANSFER_GRACE_SECONDS:
                    raise TransferInFlight("Transfer timed out")
                if snapshot.rose_active and time.time() >= snapshot.rose_deadline:
                    if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="rose_expired"):
                        ended = True  # end_call logged call_closed
                        return
                if prior_rose and not snapshot.rose_active:
                    await cancel(reply)
                    reply = None
                # Armed from persisted state only, never from caller text or model output.
                if snapshot.state != CallState.CONTAINMENT or snapshot.rose_active:
                    disconnect_deadline = None  # Rose's own deadline governs
                elif disconnect_deadline is None:
                    disconnect_deadline = loop.time() + DISCONNECT_DELAY_SECONDS
                control_at = loop.time() + CONTROL_POLL_SECONDS
            if disconnect_deadline is not None and loop.time() >= disconnect_deadline:
                if await end_call(ws, machine, sid, relay_id, alerts, reply, reason="disconnect"):
                    ended = True  # end_call logged call_closed
                    return
                disconnect_deadline = None  # Rose won the race or relay superseded; next poll decides
            if reader is None:
                reader = asyncio.create_task(ws.receive_json())
            pending = {reader, reply} if reply else {reader}
            wake = control_at if reply else min(control_at, deadline)
            if transfer_since is not None:
                wake = min(wake, transfer_since + TRANSFER_GRACE_SECONDS)
            if snapshot.rose_active:
                wake = min(wake, loop.time() + max(0, snapshot.rose_deadline - time.time()))
            if disconnect_deadline is not None:
                wake = min(wake, disconnect_deadline)
            done, _ = await asyncio.wait(
                pending,
                timeout=max(0, wake - loop.time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if reply is not None and reply in done:
                await reply
                reply = None
                if session.playback and session.playback["content"]:
                    await publish_call(
                        machine,
                        sid,
                        await machine.snapshot(sid),
                        transcript={"role": "assistant", "text": session.playback["content"]},
                    )
                deadline = loop.time() + SILENCE_SECONDS
            if reader in done:
                msg = reader.result()
                reader = None
                if not isinstance(msg, dict):
                    raise ValueError("invalid event")
                kind = msg.get("type")
                if kind == "interrupt":
                    spoken = msg.get("utteranceUntilInterrupt")
                    if not isinstance(spoken, str):
                        raise ValueError("invalid interrupt")
                    await cancel(reply)
                    reply = None
                    session.interrupt(spoken[:MAX_PROMPT_CHARS])
                    deadline = loop.time() + SILENCE_SECONDS
                    continue
                if kind == "dtmf":
                    digit = msg.get("digit")
                    if digit == "#":  # submit; digits live only in this local, never logged or published
                        attempt, dtmf = dtmf, ""
                        snapshot = await machine.snapshot(sid)  # fresh: the polled copy can lag the first digit
                        if snapshot.kin_started and snapshot.kin_challenge is None and attempt:
                            track(alerts, safeword_attempt(machine, sid, attempt, alerts))
                    elif isinstance(digit, str) and len(digit) == 1 and digit in "0123456789":
                        dtmf = (dtmf + digit)[-12:]
                    continue
                if kind in ("error", "setup"):
                    await ws.close(code=1011 if kind == "error" else 1008)
                    return
                if kind == "prompt":
                    prompt = msg.get("voicePrompt")
                    if not isinstance(prompt, str):
                        raise ValueError("invalid prompt")
                    if prompt.strip():
                        deadline = loop.time() + SILENCE_SECONDS
                        reprompted = False
                        if msg.get("last") is True:
                            await cancel(reply)
                            reply = None
                            try:
                                session.language = languages.detected(msg.get("lang"), session.language)
                                turn_id = await machine.begin_turn(
                                    sid, relay_id=relay_id, voice_language=session.language
                                )
                            except TransferInFlight:
                                # Twilio swaps this session for the <Dial>; closing first would drop the call.
                                # Bounded, so a transfer that never completes still ends the session. The reason
                                # comes from begin_turn's own transaction: re-reading state raced a transfer revert.
                                if transfer_since is None:
                                    transfer_since = loop.time()
                                if loop.time() - transfer_since >= TRANSFER_GRACE_SECONDS:
                                    raise
                                continue
                            transfer_since = None
                            await cancel(assessment)
                            # Redact before truncating so a cut number can't leave an unredacted fragment.
                            clean = clean_prompt(prompt)
                            caller_turns[turn_id] = clean
                            if session.live_phrase:
                                # Scored before this turn's reply is chosen, so a failure shapes the answer.
                                elapsed = time.monotonic() - session.live_asked_at
                                if not liveness_passed(session.live_phrase, clean, elapsed):
                                    failed = await machine.adjust(sid, {"liveness": KIN_WEIGHTS["challenge_failed"]})
                                    await publish_call(machine, sid, failed)
                                    track(alerts, deliver_alert(machine, sid, failed, []))
                                session.live_phrase = ""
                            if (
                                not session.name_checked
                                and os.getenv("LOOKUP_ENABLED") == "1"
                                and isinstance(caller, str)
                                and caller.startswith("+1")  # Caller Name covers US carriers only
                                and (claim := claimed_name(clean))
                            ):
                                session.name_checked = True
                                track(alerts, name_signal(machine, sid, caller, claim, alerts))
                            while len(caller_turns) > MAX_CALLER_TURNS:
                                del caller_turns[min(caller_turns)]
                            await publish_call(
                                machine, sid, await machine.snapshot(sid), transcript={"role": "user", "text": clean}
                            )
                            assessment = asyncio.create_task(assess(machine, sid, turn_id, caller_turns.copy(), alerts))
                            session.history.append({"role": "user", "content": clean})
                            session.trim()
                            context = [turn.copy() for turn in session.history if turn["content"]]
                            session.begin_speech()
                            reply = asyncio.create_task(session.screened_answer(ws, context, assessment))
                    elif msg.get("last") is True and reply is None:
                        deadline = loop.time()
            if reply is None and loop.time() >= deadline:
                if reprompted:
                    await ws.send_json({"type": "end"})
                    await ws.close()
                    return
                session.begin_speech()
                await session.speak(ws, session.line("reprompt", REPROMPT), last=True)
                reprompted = True
                deadline = loop.time() + SILENCE_SECONDS
    except WebSocketDisconnect:
        pass
    except RedisError:
        await ws.close(code=1011)
    except (ValueError, KeyError, TimeoutError):
        await ws.close(code=1008)
    finally:
        # A disconnect can cancel the enclosing ASGI scope midway through cleanup.
        # Bound the shield so a stalled dependency cannot keep the worker alive.
        with anyio.move_on_after(ALERT_WAIT_SECONDS + 5, shield=True) as cleanup:
            if reader is not None and not reader.done():
                await cancel(reader)
            if reply is not None and not reply.done():
                await cancel(reply)
            await cancel(assessment)
            if machine is not None:
                try:
                    # Pending urgent claims need a live call before the state closes.
                    if alerts:
                        await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)
                    with suppress(RedisError):
                        if attached:
                            closed = await machine.close_message(sid, relay_id=relay_id)
                            if closed.relay_id == relay_id:
                                if not ended:
                                    log.info("event=call_closed call_ref=%s reason=relay_exit", call_ref(sid))
                                await publish_call(machine, sid, closed)
                finally:
                    await machine.aclose()
        if cleanup.cancel_called:
            log.warning("event=relay_cleanup_timeout")
