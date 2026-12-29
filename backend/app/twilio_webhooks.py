import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import unicodedata
import uuid
from contextlib import suppress
from xml.etree import ElementTree as ET
from backend.vault.capture import record

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from redis.exceptions import RedisError
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from . import languages, transfer_guard
from .config import public_origin, relay_url
from .events import publish_call
from .logging_setup import call_ref
from .security import redact, require_twilio_form
from .state_machine import CALL_STATE_TTL_SECONDS, CallStateMachine, StateContention

router = APIRouter(prefix="/twilio", dependencies=[Depends(require_twilio_form)])
TERMINAL_STATUSES = frozenset({"completed", "failed", "busy", "no-answer", "canceled"})
TWILIO_TIMEOUT_SECONDS = 4
TWILIO_RETRY_BACKOFF_SECONDS = 0.5
log = logging.getLogger(__name__)
logging.getLogger("twilio.http_client").setLevel(logging.WARNING)  # SDK INFO logs URLs carrying Account/Call SIDs


class TwilioCallError(Exception):
    """Twilio REST call failed after all attempts; message carries no call data."""


STIR_RE = re.compile(r"[A-Za-z0-9-]{1,40}")
KIN_CHALLENGE_SECONDS = 45


@router.post("/voice")
async def voice(request: Request) -> Response:
    fields = await request.form()  # cached; require_twilio_form already verified the signature
    twiml = ET.Element("Response")
    connect = ET.SubElement(twiml, "Connect")
    # dtmfDetection: without it Twilio sends no keypad digits, so the safe-word challenge could never be answered.
    relay = ET.SubElement(connect, "ConversationRelay", url=relay_url(), interruptible="speech", dtmfDetection="true")
    languages.configure(relay)
    stir = str(fields.get("StirVerstat", ""))
    if fields.get("CallSid"):
        attestation = (
            "fail" if stir_adjustment(stir) else "pass" if stir.startswith("TN-Validation-Passed") else "unknown"
        )
        record(str(fields["CallSid"]), "start", attestation=attestation)
    if STIR_RE.fullmatch(stir):  # forwarded to the relay setup message as customParameters
        ET.SubElement(relay, "Parameter", name="stir", value=stir)
    return Response(ET.tostring(twiml, encoding="utf-8"), media_type="application/xml")


@router.post("/status", status_code=204)
async def status(request: Request) -> Response:
    fields = await request.form()  # cached; require_twilio_form already parsed and verified it
    if fields.get("CallStatus") in TERMINAL_STATUSES:
        sid = str(fields.get("CallSid", ""))
        machine = CallStateMachine.from_env()
        try:
            closed = await machine.close_message(sid, external=True)
            await transfer_guard.release(machine.redis, sid)
            if closed is not None:
                log.info("event=call_closed call_ref=%s reason=status_callback", call_ref(sid))
                await publish_call(machine, sid, closed)
        except (KeyError, ValueError):
            pass  # Unknown or missing SID: a callback never creates state.
        finally:
            await machine.aclose()
    return Response(status_code=204)


def phone(setting):
    value = os.getenv(setting, "")
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", value):
        raise RuntimeError(f"Configure {setting} with an E.164 number")
    return value


def client():
    return Client(
        os.environ["TWILIO_ACCOUNT_SID"],
        os.environ["TWILIO_AUTH_TOKEN"],
        http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_SECONDS),
    )


def send_sms(body):
    client().messages.create(from_=phone("TWILIO_PHONE_NUMBER"), to=phone("CAREGIVER_PHONE_NUMBER"), body=body)


def lookup_line_type(number):
    result = client().lookups.v2.phone_numbers(number).fetch(fields="line_type_intelligence")
    return (result.line_type_intelligence or {}).get("type")


LOOKUP_TIMEOUT_SECONDS = 3
LOOKUP_CACHE_SECONDS = 3600


async def line_type_for(machine, number):
    """Lookup line type, bounded and cached per number. The key is a hash, so no number sits in Redis."""
    key = "scamshield:lookup:" + hashlib.sha256(number.encode()).hexdigest()
    cached = await machine.redis.get(key)
    if cached:
        return cached.decode() if isinstance(cached, bytes) else cached
    async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS):
        kind = await twilio_call(lookup_line_type, number)
    if kind:  # failures and timeouts are not cached, so a later call retries
        await machine.redis.set(key, kind, ex=LOOKUP_CACHE_SECONDS)
    return kind


# CNAM fillers that carry no identity; a name made only of these counts as "no data".
CNAM_FILLER = frozenset(
    "wireless caller unavailable unknown private restricted anonymous name not available toll free cell phone".split()
)


def name_tokens(text):
    """Lowercase ASCII words of 2+ letters, accents folded ("José" -> "jose")."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {word for word in re.findall(r"[a-z]+", folded) if len(word) > 1}


def name_digest(token):
    # ponytail: unsalted, so a name list can reverse it; it only keeps plain names out of Redis for the 1 h cache.
    return hashlib.sha256(b"scamshield-cnam:" + token.encode()).hexdigest()[:16]


def lookup_caller_name(number):
    """Lookup v2 Caller Name (US carriers only, billed per request even when empty)."""
    info = client().lookups.v2.phone_numbers(number).fetch(fields="caller_name").caller_name or {}
    name = info.get("caller_name")
    return name if isinstance(name, str) and info.get("caller_type") != "BUSINESS" else None


async def caller_name_digests(machine, number):
    """Digests of the CNAM name's words; [] when there is no usable personal name. Bounded and cached like
    line_type_for, and only token digests are stored, never the name or the number."""
    key = "scamshield:cnam:" + hashlib.sha256(number.encode()).hexdigest()
    cached = await machine.redis.get(key)
    if cached:
        return json.loads(cached)
    async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS):
        name = await twilio_call(lookup_caller_name, number)
    tokens = name_tokens(name or "")
    digests = [] if tokens <= CNAM_FILLER else sorted(name_digest(t) for t in tokens)
    await machine.redis.set(key, json.dumps(digests), ex=LOOKUP_CACHE_SECONDS)  # empty is cached too: it was billed
    return digests


def update_call(sid, **changes):
    client().calls(sid).update(**changes)


async def twilio_call(fn, *args, attempts=1, **kw):
    # ponytail: retries every error class; only idempotent ops get attempts > 1
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.to_thread(fn, *args, **kw)
        except Exception as exc:
            # Avoid provider messages that can echo phone numbers and SIDs.
            code = getattr(exc, "code", None)
            log.error(
                "event=twilio_error op=%s attempt=%d/%d error_class=%s http_status=%s provider_code=%s",
                getattr(fn, "__name__", "twilio"),
                attempt,
                attempts,
                type(exc).__name__,
                getattr(exc, "status", None),
                f"E{code}" if isinstance(code, int) and 10000 <= code <= 99999 else "unknown",
            )
        if attempt < attempts:
            await asyncio.sleep(TWILIO_RETRY_BACKOFF_SECONDS)
    raise TwilioCallError(getattr(fn, "__name__", "twilio"))


def code_key(code):
    return "scamshield:sms:" + hashlib.sha256(code.encode()).hexdigest()


async def issue_code(machine, sid):
    """Independent expiring, call-bound command code for one alert."""
    while True:
        code = secrets.token_hex(5).upper()
        if await machine.redis.set(code_key(code), sid, nx=True, ex=machine.token_ttl):
            return code


async def notify_risk(machine, sid, snapshot, signals):
    if snapshot.peak_risk >= 70:
        band = "Urgent"
    elif snapshot.current_risk >= 40:
        band = "Review"
    else:
        return
    if not os.getenv("CAREGIVER_PHONE_NUMBER"):
        return
    if not await machine.claim_alert(sid, band):
        return

    try:
        code = await issue_code(machine, sid)
        body = f"{band}: risk {snapshot.current_risk}, peak {snapshot.peak_risk}."
        if signals:
            signal = signals[-1]
            quote = redact(" ".join(signal.quote.split()))[:120]
            body += f' Evidence (turn {signal.turn_id}): "{quote}".'
        body += f" Reply HANGUP {code}."
        if band == "Review":
            try:
                token = await machine.issue_approval(sid)
            except ValueError:
                pass  # A newer caller turn can make transfer ineligible during notification.
            else:
                body += f" To transfer reply APPROVE {code} {token}."
        await twilio_call(send_sms, body)
    except Exception:
        # Pre-delivery failure (ends when send_sms returns): free the band so a later turn re-sends.
        try:
            await machine.release_alert(sid, band)
        except Exception as exc:
            log.error("event=alert_release_failed error_class=%s", type(exc).__name__)
        raise


def stir_adjustment(stir):
    """Failed or missing attestation adds risk. Passed or unreported adds nothing; never blocks alone."""
    return 15 if stir and (stir.startswith("TN-Validation-Failed") or stir == "No-TN-Validation") else 0


async def start_kinship_check(machine, sid):
    """Text the registered relative while the call is live. A cloned voice cannot answer this out of band."""
    if not os.getenv("CAREGIVER_PHONE_NUMBER"):
        return
    configured = await machine.safeword_configured()
    if not await machine.start_kinship(sid, challenge_seconds=KIN_CHALLENGE_SECONDS if configured else None):
        return
    code = await issue_code(machine, sid)
    body = f"ScamShield: a caller on your loved one's line says they are family. Is that you? Reply YES {code} or IMPOSTOR {code}."
    await twilio_call(send_sms, body)


ROOM_PREFIX = "scamshield:room:"  # + opaque room name -> caller CallSid (Guardian Whisper bridge, ADR-027)


def whisper_bridge_on() -> bool:
    return os.getenv("WHISPER_BRIDGE") == "1"


def conference_dial(root, room):
    dial = ET.SubElement(root, "Dial")
    if whisper_bridge_on() and os.getenv("SENIOR_MEDIA_BRIDGE") == "1":
        dial.set("action", f"{public_origin()}/twilio/conference-exit?room={room}")
        dial.set("method", "POST")
    return dial


def relay_twiml(*, containment_only=False) -> str:
    root = ET.Element("Response")
    connect = ET.SubElement(root, "Connect")
    relay = ET.SubElement(connect, "ConversationRelay", url=relay_url(), interruptible="speech", dtmfDetection="true")
    languages.configure(relay)
    if containment_only:
        ET.SubElement(relay, "Parameter", name="handoff", value="containment")
    return ET.tostring(root, encoding="unicode")


async def transfer_call(machine, sid, token):
    number = phone("SENIOR_PHONE_NUMBER")
    if not await machine.approve_transfer(sid, token, authenticated=True):
        raise ValueError("Invalid approval")
    record(sid, "action", actor="caregiver", action="transfer", outcome="authorized")
    root = ET.Element("Response")
    room = None
    if whisper_bridge_on():
        # The caller waits in an opaque room; /twilio/conference dials the senior once the caller joins (ADR-027).
        room = uuid.uuid4().hex
        conference = ET.SubElement(
            conference_dial(root, room),
            "Conference",
            participantLabel="caller",
            endConferenceOnExit="true",  # press 9 moves the caller out, which ends the room and drops the senior
            beep="false",
            waitUrl="",
            statusCallback=public_origin() + "/twilio/conference",
            statusCallbackEvent="join end",
        )
        conference.text = room
    else:
        ET.SubElement(root, "Dial", {"timeLimit": "3600"} if transfer_guard.enforced() else {}).text = number
    try:
        if room:
            await machine.redis.set(ROOM_PREFIX + room, sid, ex=CALL_STATE_TTL_SECONDS)
        await machine.check_dial(sid, reserve=True)
        # One attempt: a retry could dial twice. The credential stays consumed on failure (ADR-014).
        await twilio_call(update_call, sid, twiml=ET.tostring(root, encoding="unicode"))
        record(sid, "action", actor="caregiver", action="transfer", outcome="accepted")
    except (TwilioCallError, transfer_guard.Paused, RedisError, KeyError):
        record(sid, "action", actor="caregiver", action="transfer", outcome="unconfirmed")
        if room:
            with suppress(RedisError):
                await machine.redis.delete(ROOM_PREFIX + room)
        # Staying in APPROVED_TRANSFER would block every later caller turn and drop the call; resume screening.
        with suppress(RedisError):  # keep the Twilio error (502 / empty TwiML); the relay's grace bound still applies
            await publish_call(machine, sid, await machine.cancel_transfer(sid))
        raise
    snapshot = None
    with suppress(RedisError):  # the call is already transferred; a dashboard publish failure must not 500
        snapshot = await machine.snapshot(sid)
        await publish_call(machine, sid, snapshot)
    if snapshot is not None and room is None:
        await notify_senior(snapshot)


# Fallback B (ADR-020): with no live coach leg, the senior gets one fixed safety text as the cold <Dial> starts.
# Templated by band; never carries caller text.
SENIOR_NOTICE = {
    "review": "ScamShield: this caller was flagged for review. Never share codes or send money. Hang up if unsure.",
    "clear": "ScamShield: caller screened. Even so, never share codes or send money on a call.",
}


def send_senior_sms(body):
    client().messages.create(from_=phone("TWILIO_PHONE_NUMBER"), to=phone("SENIOR_PHONE_NUMBER"), body=body)


async def notify_senior(snapshot):
    if os.getenv("SENIOR_TRANSFER_SMS") != "1":
        return
    try:
        band = "review" if snapshot.current_risk >= 40 else "clear"
        await twilio_call(
            send_senior_sms, languages.line(languages.selected("SENIOR_LANGUAGE"), band, SENIOR_NOTICE[band])
        )
    except Exception as exc:  # best effort: the transfer already happened
        log.error("event=senior_notice_failed error_class=%s", type(exc).__name__)


async def hangup_call(machine, sid):
    record(sid, "action", actor="caregiver", action="hangup", outcome="authorized")
    try:
        closed = await machine.close_message(sid)
        log.info("event=call_closed call_ref=%s reason=hangup", call_ref(sid))
    except StateContention:
        closed = None
    try:
        await twilio_call(update_call, sid, status="completed", attempts=2)
    except TwilioCallError:
        record(sid, "action", actor="caregiver", action="hangup", outcome="unconfirmed")
        raise
    else:
        record(sid, "action", actor="caregiver", action="hangup", outcome="accepted")
    finally:
        if closed is not None:
            record(sid, "assessment", snapshot=closed)


async def senior_digit(machine, sid, digits):
    """Senior's keypad on a bridged call. Exactly "9" pulls the caller back to the relay (containment) and drops
    the senior's leg; any other input, or a 9 when not bridged, is ignored. Code decides; no model is involved.
    With SENIOR_MEDIA_BRIDGE the authenticated senior stream supplies digits directly (ADR-027)."""
    if digits != "9":
        return False
    return await contain_bridged(machine, sid, by="senior")


async def contain_bridged(machine, sid, *, by, media_room=None):
    """Pull a bridged caller back to the relay in permanent containment, dropping the senior. `by` is "senior"
    (keypad 9) or "caregiver" (dashboard Contain, fallback B). False when the call is not bridged."""
    if media_room is not None and by != "senior":
        raise ValueError("Only the senior media stream can request a conference exit")
    try:
        snapshot = await machine.escalate(sid)
    except (KeyError, ValueError):
        return False  # not bridged, unknown, or already escalated: a repeated 9 does nothing
    if media_room is not None:
        # Conference-end may remove the room mapping before Dial.action runs.
        # Keep a separate, short-lived call-bound authorization for the handoff.
        await machine.redis.set(f"{ROOM_PREFIX}{media_room}:exit:{sid}", "1", ex=60)
    with suppress(RedisError):
        await publish_call(machine, sid, snapshot)
    if media_room is not None:
        log.info("event=containment_requested call_ref=%s by=senior", call_ref(sid))
        record(sid, "action", actor=by, action="contain", outcome="authorized")
        return True
    try:
        # Replacing the caller's TwiML ends the <Dial>, which removes the senior. Idempotent, so 2 attempts.
        await twilio_call(update_call, sid, twiml=relay_twiml(), attempts=2)
    except TwilioCallError:
        # The risk lock must survive a failed redirect. The phone connection is still uncertain.
        log.warning("event=containment_unconfirmed call_ref=%s by=%s", call_ref(sid), by)
        record(sid, "action", actor=by, action="contain", outcome="unconfirmed")
        if by == "caregiver":
            raise  # dashboard maps this to 502
        notice = "the senior pressed 9 and may still be connected."
    else:
        log.info("event=call_contained call_ref=%s by=%s", call_ref(sid), by)
        record(sid, "action", actor=by, action="contain", outcome="accepted")
        notice = "the senior pressed 9. The phone service accepted the redirect."
    if by == "senior":
        await notify_senior_exit(machine, sid, notice)
    return True


async def notify_senior_exit(machine, sid, notice):
    if os.getenv("CAREGIVER_PHONE_NUMBER"):
        try:
            code = await issue_code(machine, sid)
            await twilio_call(send_sms, f"Urgent: {notice} Reply HANGUP {code}.")
        except Exception as exc:
            log.error("event=alert_failed error_class=%s", type(exc).__name__)


@router.post("/sms")
async def sms(request: Request):
    fields = await request.form()
    try:
        trusted = fields.get("From") == phone("CAREGIVER_PHONE_NUMBER") and fields.get("To") == phone(
            "TWILIO_PHONE_NUMBER"
        )
    except RuntimeError:
        trusted = False  # Unconfigured channel cannot authenticate the sender: fail closed.
    if not trusted:
        raise HTTPException(403, "Unrecognized caregiver channel")
    # The alert ends each command with a period; a caregiver copying "HANGUP C159A1DC22." must still work.
    # Codes are hex and tokens are URL-safe base64, so trailing sentence punctuation is never part of them.
    parts = str(fields.get("Body", "")).strip().rstrip(".!?,").split()
    command = parts[0].upper() if parts else ""
    response = Response("<Response/>", media_type="application/xml")
    allowed = {("HANGUP", 2), ("APPROVE", 3), ("YES", 2), ("IMPOSTOR", 2)}
    if (command, len(parts)) not in allowed or not re.fullmatch("[0-9A-Fa-f]{10}", parts[1]):
        return response
    key = code_key(parts[1].upper())
    machine = CallStateMachine.from_env()
    try:
        raw = await (machine.redis.get(key) if command == "APPROVE" else machine.redis.getdel(key))
        if raw is not None:
            sid = raw.decode() if isinstance(raw, bytes) else raw
            if command == "HANGUP":
                await hangup_call(machine, sid)
            elif command == "APPROVE":
                await transfer_call(machine, sid, parts[2])
            else:
                snapshot = await machine.record_kinship(sid, reply=command)
                await publish_call(machine, sid, snapshot)
                await notify_risk(machine, sid, snapshot, [])
    except (KeyError, ValueError, RuntimeError, TwilioCallError, StateContention):
        # Expired/stale/replayed command, missing SENIOR_PHONE_NUMBER, or Twilio failure
        # (code/token already consumed): uniform empty TwiML.
        pass
    finally:
        await machine.aclose()
    return response
