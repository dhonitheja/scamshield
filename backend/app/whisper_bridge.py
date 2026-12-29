"""Guardian Whisper bridge (ADR-027). Off unless WHISPER_BRIDGE=1 (fail closed: every route 404s / closes 1008).

Flow: transfer_call puts the caller in an opaque room (label `caller`). On the caller's join, this dials the senior
into the room (label `senior`). On the senior's join, it adds a coach leg (`Coaching`, only the senior hears it) whose
TwiML app or external SIP route connects ConversationRelay to /ws/whisper. That socket classifies what it
hears and plays only fixed `whisper.TEMPLATES` lines chosen by `whisper.decide`; a keypad 9 runs `senior_digit`.
The model never controls the call and caller text never enters a whisper. No recording.

UNPROVEN LIVE (ADR-020): that the SIP coach leg carries audio both ways, that `X-Room` reaches the SIP webhook, and
that the coach leg receives the senior's DTMF. A failed coach join leaves the call running (IDEA.md section 6).
"""

import asyncio
import logging
import os
import re
import time
from contextlib import suppress
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from . import twilio_webhooks as hooks
from . import ai_guard, languages, senior_media, transfer_guard
from backend.vault.capture import record
from .classifier import classify_turn
from .config import public_origin
from .events import publish_call
from .logging_setup import call_ref
from .security import require_twilio_form, valid_ws_signature
from .state_machine import CALL_STATE_TTL_SECONDS, CallState, CallStateMachine
from .whisper import APP_TEMPLATES, TEMPLATES, decide
from .ws_relay import clean_prompt

router = APIRouter(prefix="/twilio", dependencies=[Depends(require_twilio_form)])
ws_router = APIRouter()
ws_router.add_api_websocket_route(senior_media.PATH, senior_media.relay)
log = logging.getLogger(__name__)

ROOM_RE = re.compile(r"[0-9a-f]{32}")
SID_RE = re.compile(r"CA[0-9a-fA-F]{32}")
SIP_RE = re.compile(r"sip:[A-Za-z0-9._-]+@[A-Za-z0-9.-]+")  # no params or headers: X-Room is the only one we add
SENIOR_RING_SECONDS = 30
COACH_SECONDS = 3600  # Twilio TimeLimit on the coach leg and the socket's own hard cap
SETUP_SECONDS = 15
MAX_ASSESSMENTS = 3  # in-flight classifier calls per coach socket; extra final prompts are skipped
NOT_ANSWERED = frozenset({"no-answer", "busy", "failed", "canceled"})


def enabled() -> bool:
    return hooks.whisper_bridge_on()


def whisper_url() -> str:
    return "wss://" + public_origin().removeprefix("https://") + "/ws/whisper"


def create_participant(conference_sid, **kw):
    return hooks.client().conferences(conference_sid).participants.create(**kw).call_sid


async def caller_for(machine, room):
    if not ROOM_RE.fullmatch(room):
        return None
    raw = await machine.redis.get(hooks.ROOM_PREFIX + room)
    caller = raw.decode() if isinstance(raw, bytes) else raw
    if not caller:
        return None
    # Room cleanup may arrive after containment, hangup, or call-state expiry.
    try:
        snapshot = await machine.snapshot(caller)
    except KeyError:
        return None
    return caller if snapshot.state == CallState.APPROVED_TRANSFER else None


async def once(machine, room, leg):
    """True the first time `leg` is claimed for this room: Twilio may deliver a join callback more than once."""
    return bool(await machine.redis.set(f"{hooks.ROOM_PREFIX}{room}:{leg}", "1", nx=True, ex=CALL_STATE_TTL_SECONDS))


async def resume_screening(machine, room):
    """The senior never joined: send the caller back to the screening relay. GETDEL makes it run once per room."""
    raw = await machine.redis.getdel(hooks.ROOM_PREFIX + room)
    caller = raw.decode() if isinstance(raw, bytes) else raw
    if not caller:
        return
    try:
        snapshot = await machine.cancel_transfer(caller)
    except (KeyError, RedisError):
        return
    if snapshot.state in (CallState.MESSAGE_CLOSED, CallState.CONTAINMENT):
        return  # caller hung up or the senior already pressed 9
    log.info("event=bridge_unanswered call_ref=%s", call_ref(caller))
    with suppress(RedisError):
        await publish_call(machine, caller, snapshot)
    with suppress(hooks.TwilioCallError):
        await hooks.twilio_call(hooks.update_call, caller, twiml=hooks.relay_twiml(), attempts=2)


async def add_senior(machine, room, conference_sid):
    try:
        caller = await caller_for(machine, room)
        if not caller:
            return
        await machine.check_dial(caller)
        if senior_media.enabled():
            await senior_media.dial(
                machine,
                room,
                conference_sid,
                hooks.phone("TWILIO_PHONE_NUMBER"),
                hooks.phone("SENIOR_PHONE_NUMBER"),
                limit=COACH_SECONDS,
                timeout=SENIOR_RING_SECONDS,
            )
            return
        await hooks.twilio_call(
            create_participant,
            conference_sid,
            from_=hooks.phone("TWILIO_PHONE_NUMBER"),
            to=hooks.phone("SENIOR_PHONE_NUMBER"),
            label="senior",
            **({"time_limit": 3600} if transfer_guard.enforced() else {}),
            end_conference_on_exit=True,
            beep="false",
            timeout=SENIOR_RING_SECONDS,
            status_callback=f"{public_origin()}/twilio/senior-leg?room={room}",
            status_callback_event=["completed"],
        )
    except (hooks.TwilioCallError, RuntimeError, transfer_guard.Paused):
        await resume_screening(machine, room)


def coach_destination(room):
    if not ROOM_RE.fullmatch(room):
        return None
    app = os.getenv("COACH_APP_SID")
    if app:
        if not re.fullmatch(r"AP[0-9a-fA-F]{32}", app):
            return None
        return {"to": f"app:{app}?coachRoom={room}"}
    uri = os.getenv("COACH_SIP_URI", "")
    username = os.getenv("COACH_SIP_USERNAME")
    password = os.getenv("COACH_SIP_PASSWORD")
    if username and password and SIP_RE.fullmatch(uri):
        return dict(to=f"{uri}?X-Room={room}", sip_auth_username=username, sip_auth_password=password)
    return None


async def coach_loss(machine, room, reason):
    if not transfer_guard.enforced():
        return
    try:
        async with asyncio.timeout(5):
            if not await caller_for(machine, room) or not await once(machine, room, "loss"):
                return
            log.error("event=coach_unavailable reason=%s", reason)
            await machine.redis.set(transfer_guard.COACH_LOSS, "1", ex=900)
            await hooks.twilio_call(
                hooks.send_sms,
                "ScamShield: live warnings may be disconnected. Check the active call and use Contain or Hang up if unsure.",
            )
    except Exception as exc:
        log.error("event=coach_notice_failed error_class=%s", type(exc).__name__)


async def add_coach(room, conference_sid, senior_sid):
    destination = coach_destination(room)
    if not destination or not SID_RE.fullmatch(senior_sid):
        log.warning("event=coach_skipped reason=unconfigured")
        return
    try:
        await hooks.twilio_call(
            create_participant,
            conference_sid,
            from_=hooks.phone("TWILIO_PHONE_NUMBER"),
            **destination,
            label="coach",
            coaching=True,
            call_sid_to_coach=senior_sid,
            beep="false",
            time_limit=COACH_SECONDS,
        )
        return True
    except (hooks.TwilioCallError, RuntimeError):
        log.warning("event=coach_failed")  # the bridged call goes on without the coach


@router.post("/conference", status_code=204)
async def conference(request: Request) -> Response:
    if not enabled():
        raise HTTPException(404)
    fields = await request.form()
    room = str(fields.get("FriendlyName", ""))
    event, label = fields.get("StatusCallbackEvent"), fields.get("ParticipantLabel")
    conference_sid, participant = str(fields.get("ConferenceSid", "")), str(fields.get("CallSid", ""))
    machine = CallStateMachine.from_env()
    try:
        # Cleanup must not depend on call state: after containment or hangup caller_for returns None.
        caller = None if event == "conference-end" else await caller_for(machine, room)
        if event == "conference-end" and ROOM_RE.fullmatch(room):
            await machine.redis.delete(hooks.ROOM_PREFIX + room)
        elif caller is None:
            pass  # a room we did not open (or already resumed): never acted on
        elif event == "participant-join" and label == "caller" and participant == caller:
            if await once(machine, room, "senior"):
                await add_senior(machine, room, conference_sid)
        elif event == "participant-join" and label == "senior":
            if await once(machine, room, "coach"):
                try:
                    await machine.check_dial(caller)
                except transfer_guard.Paused:
                    log.warning("event=coach_skipped reason=transfer_paused")
                    await coach_loss(machine, room, "paused")
                else:
                    if not await add_coach(room, conference_sid, participant):
                        await coach_loss(machine, room, "join_failed")
    finally:
        await machine.aclose()
    return Response(status_code=204)


@router.post("/conference-exit")
async def conference_exit(request: Request, room: str = "") -> Response:
    """Resume only the original caller after a senior-initiated exit."""
    if not senior_media.enabled():
        raise HTTPException(404)
    sid = str((await request.form()).get("CallSid", ""))
    hangup = Response("<Response><Hangup/></Response>", media_type="application/xml")
    if not ROOM_RE.fullmatch(room) or not SID_RE.fullmatch(sid):
        return hangup
    machine = CallStateMachine.from_env()
    try:
        if not await machine.redis.getdel(f"{hooks.ROOM_PREFIX}{room}:exit:{sid}"):
            return hangup
        if (await machine.snapshot(sid)).state != CallState.CONTAINMENT:
            return hangup
        log.info("event=containment_callback call_ref=%s", call_ref(sid))
        return Response(hooks.relay_twiml(containment_only=True), media_type="application/xml")
    except (KeyError, RedisError):
        return hangup
    finally:
        await machine.aclose()


@router.post("/senior-leg", status_code=204)
async def senior_leg(request: Request, room: str = "") -> Response:
    if not enabled():
        raise HTTPException(404)
    fields = await request.form()
    if fields.get("CallStatus") in NOT_ANSWERED and ROOM_RE.fullmatch(room):
        machine = CallStateMachine.from_env()
        try:
            await resume_screening(machine, room)
        finally:
            await machine.aclose()
    return Response(status_code=204)


@router.post("/whisper")
async def whisper_voice(request: Request) -> Response:
    """Start ConversationRelay only for a room with a currently approved transfer."""
    if not enabled():
        raise HTTPException(404)
    fields = await request.form()
    room = str(fields.get("SipHeader_X-Room", ""))
    ticket = fields.get("mediaLink") or request.query_params.get("mediaLink")
    if ticket:
        return await senior_media.response(str(ticket), str(fields.get("CallSid", "")))
    if os.getenv("COACH_APP_SID"):
        room = str(fields.get("coachRoom") or request.query_params.get("coachRoom", ""))
        log.info("event=coach_request room_present=%s", bool(ROOM_RE.fullmatch(room)))
    twiml = ET.Element("Response")
    machine = CallStateMachine.from_env()
    try:
        caller = await caller_for(machine, room)
    except RedisError:
        log.warning("event=coach_skipped reason=room_unavailable")
        caller = None
    finally:
        await machine.aclose()
    if caller:
        connect = ET.SubElement(twiml, "Connect")
        relay = ET.SubElement(
            connect, "ConversationRelay", url=whisper_url(), interruptible="none", dtmfDetection="true"
        )
        languages.configure(relay, coach=True)
        ET.SubElement(relay, "Parameter", name="room", value=room)
    else:
        ET.SubElement(twiml, "Hangup")
    return Response(ET.tostring(twiml, encoding="utf-8"), media_type="application/xml")


async def categories_for(redis, turn_id, turns):
    """Keep unavailable assessment separate from a verified empty result."""
    try:
        result = await ai_guard.classify(redis, classify_turn, turn_id, turns)
    except Exception as exc:
        log.warning("event=assessment_failed channel=whisper error_class=%s", type(exc).__name__)
        if ai_guard.enabled():
            return None
        return set()
    return {signal.category for signal in result.signals}


@ws_router.websocket("/ws/whisper")
async def coach(ws: WebSocket) -> None:
    if not enabled() or not valid_ws_signature(ws, whisper_url()):
        log.warning("event=signature_rejected channel=ws")
        await ws.close(code=1008)
        return
    await ws.accept()
    machine = CallStateMachine.from_env()
    pending: set[asyncio.Task] = set()
    last_played: dict = {}
    outage_notified = False
    attached_room = None
    started = time.monotonic()
    turn = 0

    async def still_active():
        if not isinstance(room, str) or not room:
            return False
        try:
            return await asyncio.wait_for(machine.transfer_active(caller, hooks.ROOM_PREFIX + room), 1)
        except (RedisError, TimeoutError, ValueError, KeyError, TypeError):
            log.warning("event=whisper_skipped reason=state_unavailable")
            return False

    async def assess(turn_id, text):
        nonlocal outage_notified
        received = time.monotonic()
        found = await categories_for(machine.redis, turn_id, {turn_id: text})
        if found is None:
            if not await still_active() or outage_notified:
                return
            outage_notified = True
            code = languages.selected("SENIOR_LANGUAGE")
            try:
                await ws.send_json(
                    {
                        "type": "text",
                        "token": languages.OUTAGE[code],
                        "last": True,
                        "interruptible": False,
                        **languages.voice(code),
                    }
                )
                log.warning("event=coach_degraded")
            finally:
                await ai_guard.notify(machine.redis)
            return
        # The senior can exit while the classifier is running.
        if not found or not await still_active():
            return
        # ponytail: CR does not say who is speaking, so nothing queues; code/payment interrupt anyway (ADR-027)
        choice = decide(found, last_played, time.monotonic(), senior_speaking=False)
        if choice:
            category, _ = choice
            last_played[category] = time.monotonic()
            lines = APP_TEMPLATES if os.getenv("COACH_APP_SID") else TEMPLATES
            token = languages.warning(
                category, lines[category], can_exit=senior_media.enabled() or not os.getenv("COACH_APP_SID")
            )
            await ws.send_json(
                {
                    "type": "text",
                    "token": token,
                    "last": True,
                    "interruptible": False,
                    **languages.voice(languages.selected("SENIOR_LANGUAGE")),
                }
            )
            log.info("event=whisper_sent category=%s elapsed_seconds=%.3f", category.value, time.monotonic() - received)
            record(caller, "action", actor="guardian", action="whisper", outcome="sent", template=category.value)

    try:
        setup = await asyncio.wait_for(ws.receive_json(), SETUP_SECONDS)
        params = setup.get("customParameters") if isinstance(setup, dict) else None
        room = params.get("room") if isinstance(params, dict) else None
        caller = await caller_for(machine, room) if isinstance(room, str) else None
        if not isinstance(setup, dict) or setup.get("type") != "setup" or not caller:
            await ws.close(code=1008)
            return
        log.info("event=coach_attached call_ref=%s", call_ref(caller))
        attached_room = room
        while (left := COACH_SECONDS - (time.monotonic() - started)) > 0:
            try:
                msg = await asyncio.wait_for(ws.receive_json(), left)
            except TimeoutError:
                break  # hard cap reached: hand the leg back to Twilio below
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "dtmf" and msg.get("digit") == "9" and not senior_media.enabled():
                log.info("event=coach_digit_received")
                await hooks.senior_digit(machine, caller, "9")
            elif kind == "prompt" and msg.get("last"):
                if not await still_active():
                    break
                pending = {t for t in pending if not t.done()}
                if len(pending) >= MAX_ASSESSMENTS:
                    log.warning("event=whisper_skipped reason=busy")
                    continue
                turn += 1
                pending.add(asyncio.create_task(assess(turn, clean_prompt(str(msg.get("voicePrompt", ""))))))
        await ws.send_json({"type": "end"})
    except (WebSocketDisconnect, TimeoutError, ValueError, RedisError):
        pass
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if attached_room:
            await coach_loss(machine, attached_room, "disconnect")
        await machine.aclose()
        log.info("event=coach_closed turns=%d", turn)
