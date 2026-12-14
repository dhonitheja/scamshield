import asyncio
import hashlib
import logging
import os
import re
import secrets
from contextlib import suppress
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from redis.exceptions import RedisError
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from .config import relay_url
from .events import publish_call
from .logging_setup import call_ref
from .security import redact, require_twilio_form
from .state_machine import CallStateMachine, StateContention

router = APIRouter(prefix="/twilio", dependencies=[Depends(require_twilio_form)])
TERMINAL_STATUSES = frozenset({"completed", "failed", "busy", "no-answer", "canceled"})
TWILIO_TIMEOUT_SECONDS = 4
TWILIO_RETRY_BACKOFF_SECONDS = 0.5
log = logging.getLogger(__name__)
logging.getLogger("twilio.http_client").setLevel(logging.WARNING)  # SDK INFO logs URLs carrying Account/Call SIDs


class TwilioCallError(Exception):
    """Twilio REST call failed after all attempts; message carries no call data."""


@router.post("/voice")
async def voice() -> Response:
    twiml = ET.Element("Response")
    connect = ET.SubElement(twiml, "Connect")
    ET.SubElement(connect, "ConversationRelay", url=relay_url(), interruptible="speech")
    return Response(ET.tostring(twiml, encoding="utf-8"), media_type="application/xml")


@router.post("/status", status_code=204)
async def status(request: Request) -> Response:
    fields = await request.form()  # cached; require_twilio_form already parsed and verified it
    if fields.get("CallStatus") in TERMINAL_STATUSES:
        sid = str(fields.get("CallSid", ""))
        machine = CallStateMachine.from_env()
        try:
            closed = await machine.close_message(sid, external=True)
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


def update_call(sid, **changes):
    client().calls(sid).update(**changes)


async def twilio_call(fn, *args, attempts=1, **kw):
    # ponytail: retries every error class; only idempotent ops get attempts > 1
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.to_thread(fn, *args, **kw)
        except Exception as exc:
            # Twilio errors echo numbers and SIDs: class and HTTP status only.
            log.error(
                "event=twilio_error op=%s attempt=%d/%d error_class=%s http_status=%s",
                getattr(fn, "__name__", "twilio"),
                attempt,
                attempts,
                type(exc).__name__,
                getattr(exc, "status", None),
            )
        if attempt < attempts:
            await asyncio.sleep(TWILIO_RETRY_BACKOFF_SECONDS)
    raise TwilioCallError(getattr(fn, "__name__", "twilio"))


def code_key(code):
    return "scamshield:sms:" + hashlib.sha256(code.encode()).hexdigest()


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
        # Each delivered alert gets an independent expiring, call-bound command code.
        while True:
            code = secrets.token_hex(5).upper()
            if await machine.redis.set(code_key(code), sid, nx=True, ex=machine.token_ttl):
                break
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


async def transfer_call(machine, sid, token):
    number = phone("SENIOR_PHONE_NUMBER")
    if not await machine.approve_transfer(sid, token, authenticated=True):
        raise ValueError("Invalid approval")
    root = ET.Element("Response")
    ET.SubElement(root, "Dial").text = number
    try:
        # One attempt: a retry could dial twice. The credential stays consumed on failure (ADR-014).
        await twilio_call(update_call, sid, twiml=ET.tostring(root, encoding="unicode"))
    except TwilioCallError:
        # Staying in APPROVED_TRANSFER would block every later caller turn and drop the call; resume screening.
        with suppress(RedisError):  # keep the Twilio error (502 / empty TwiML); the relay's grace bound still applies
            await publish_call(machine, sid, await machine.cancel_transfer(sid))
        raise
    with suppress(RedisError):  # the call is already transferred; a dashboard publish failure must not 500
        await publish_call(machine, sid, await machine.snapshot(sid))


async def hangup_call(machine, sid):
    try:
        await machine.close_message(sid)
        log.info("event=call_closed call_ref=%s reason=hangup", call_ref(sid))
    except StateContention:
        pass  # fail-safe: still end the call; /twilio/status (ADR-013) or the state TTL closes the state
    await twilio_call(update_call, sid, status="completed", attempts=2)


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
    if (command, len(parts)) not in {("HANGUP", 2), ("APPROVE", 3)} or not re.fullmatch("[0-9A-Fa-f]{10}", parts[1]):
        return response
    key = code_key(parts[1].upper())
    machine = CallStateMachine.from_env()
    try:
        raw = await (machine.redis.getdel(key) if command == "HANGUP" else machine.redis.get(key))
        if raw is not None:
            sid = raw.decode() if isinstance(raw, bytes) else raw
            if command == "HANGUP":
                await hangup_call(machine, sid)
            else:
                await transfer_call(machine, sid, parts[2])
    except (KeyError, ValueError, RuntimeError, TwilioCallError, StateContention):
        # Expired/stale/replayed command, missing SENIOR_PHONE_NUMBER, or Twilio failure
        # (code/token already consumed): uniform empty TwiML.
        pass
    finally:
        await machine.aclose()
    return response
