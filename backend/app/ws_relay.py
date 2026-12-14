"""Per-connection ConversationRelay screening loop."""

import asyncio
import logging
import os
import time
from uuid import uuid4
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import dataclass, field

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from .classifier import anthropic_client, classify_turn, verify
from .events import publish_call
from .logging_setup import call_ref
from .personas import GREETING, ROSE_PROMPT, SCREENER_PROMPT
from .twilio_webhooks import notify_risk, twilio_call, update_call
from .security import redact, valid_ws_signature
from .state_machine import CallState, CallStateMachine, TransferInFlight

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
CONTAIN = "I can't put this call through. You can leave a brief message, but please leave out private details."
CONTAIN_FOLLOWUPS = (
    "I understand. I can't authorize payments or share personal information.",
    "Any request will need to be checked independently. There's no need to repeat it.",
    "I can't take further action on this call. Thank you for calling.",
)
History = list[dict[str, str]]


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
    history: History = field(default_factory=list)
    playback: dict[str, str] | None = None
    containment_replies: int = 0

    def begin_speech(self) -> None:
        self.playback = {"role": "assistant", "content": ""}
        self.history.append(self.playback)

    def interrupt(self, spoken: str) -> None:
        if self.playback is not None:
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
        await ws.send_json({"type": "text", "token": token, "last": last})

    async def answer(self, ws: WebSocket, context: History, *, rose=False) -> None:
        try:
            async with asyncio.timeout(RESPONSE_SECONDS):
                stream = stream_reply(context, system=ROSE_PROMPT) if rose else stream_reply(context)
                async with aclosing(stream) as tokens:  # type: ignore[type-var]  # stream_reply is an async generator
                    async for token in tokens:
                        await self.speak(ws, token, last=False)
        except WebSocketDisconnect:
            raise
        except Exception:
            # Close the current talk cycle even when the provider stalls mid-sentence.
            await self.speak(ws, " " + FALLBACK, last=True)
            return
        await self.speak(ws, "" if self.playback["content"] else FALLBACK, last=True)  # type: ignore[index]  # begin_speech() set playback; interrupt() clears it only after cancelling this task

    async def screened_answer(self, ws, context, assessment):
        # Barge-in interrupts playback without cancelling verification of the caller turn.
        snapshot = await asyncio.shield(assessment)
        if snapshot is None:
            await self.speak(ws, FALLBACK, last=True)
        elif snapshot.rose_active:
            await self.answer(ws, context, rose=True)
        elif snapshot.state == CallState.CONTAINMENT:
            # Keep high-risk replies deterministic and never promise a callback.
            count = self.containment_replies
            line = CONTAIN if not count else CONTAIN_FOLLOWUPS[(count - 1) % len(CONTAIN_FOLLOWUPS)]
            await self.speak(ws, line, last=True)
            self.containment_replies += 1
        elif snapshot.state == CallState.REVIEW:
            await self.speak(ws, CLARIFY, last=True)
        else:
            await self.answer(ws, context)


async def deliver_alert(machine, sid, snapshot, signals):
    try:
        await notify_risk(machine, sid, snapshot, signals)
    except Exception as exc:
        log.error("event=alert_failed error_class=%s", type(exc).__name__)


async def assess(machine, sid, turn_id, turns, alerts):
    try:
        async with asyncio.timeout(RESPONSE_SECONDS):
            result = await classify_turn(turn_id, turns)
            verified = verify(result, turn_id, turns)
            snapshot = await machine.apply_classification(sid, verified, turns)
            if snapshot is not None:
                await publish_call(machine, sid, snapshot, evidence=verified.signals)
                alert = asyncio.create_task(deliver_alert(machine, sid, snapshot, verified.signals))
                alerts.add(alert)
                alert.add_done_callback(alerts.discard)
            return snapshot
    except Exception as exc:
        log.warning("event=assessment_failed call_ref=%s error_class=%s", call_ref(sid), type(exc).__name__)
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
        snapshot = await machine.attach(sid, relay_id)
        attached = True
        log.info("event=call_attached call_ref=%s", call_ref(sid))
        session.begin_speech()
        await session.speak(ws, GREETING, last=True)
        await publish_call(machine, sid, snapshot, transcript={"role": "assistant", "text": GREETING})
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
                                turn_id = await machine.begin_turn(sid, relay_id=relay_id)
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
                await session.speak(ws, REPROMPT, last=True)
                reprompted = True
                deadline = loop.time() + SILENCE_SECONDS
    except WebSocketDisconnect:
        pass
    except RedisError:
        await ws.close(code=1011)
    except (ValueError, KeyError, TimeoutError):
        await ws.close(code=1008)
    finally:
        # A failed reader has already delivered its exception through result().
        if reader is not None and not reader.done():
            await cancel(reader)
        if reply is not None and not reply.done():
            await cancel(reply)
        await cancel(assessment)
        if machine is not None:
            try:
                # Alerts first: a pending Urgent claim must see a live call, not MESSAGE_CLOSED.
                if alerts:
                    await asyncio.wait(alerts, timeout=ALERT_WAIT_SECONDS)
                # StateContention/outage on teardown: /twilio/status and the state TTL reconcile
                with suppress(RedisError):
                    if attached:
                        closed = await machine.close_message(sid, relay_id=relay_id)
                        if closed.relay_id == relay_id:
                            if not ended:
                                log.info("event=call_closed call_ref=%s reason=relay_exit", call_ref(sid))
                            await publish_call(machine, sid, closed)
            finally:
                await machine.aclose()
