import asyncio
import hashlib
import os
import re
import secrets
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from twilio.rest import Client

from .config import relay_url
from .events import publish_call
from .security import redact, require_twilio_form
from .state_machine import CallStateMachine

router = APIRouter(prefix="/twilio", dependencies=[Depends(require_twilio_form)])
TERMINAL_STATUSES = frozenset({"completed", "failed", "busy", "no-answer", "canceled"})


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
                await publish_call(machine, sid, closed)
        except (KeyError, ValueError):
            pass  # Unknown or missing SID: a callback never creates state.
        finally:
            await machine.redis.aclose()
    return Response(status_code=204)


def phone(setting):
    value = os.getenv(setting, "")
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", value):
        raise RuntimeError(f"Configure {setting} with an E.164 number")
    return value


def client():
    return Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])


def send_sms(body):
    client().messages.create(from_=phone("TWILIO_PHONE_NUMBER"),
                             to=phone("CAREGIVER_PHONE_NUMBER"), body=body)


def update_call(sid, **changes):
    client().calls(sid).update(**changes)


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

    # Each delivered alert gets an independent expiring, call-bound command code.
    while True:
        code = secrets.token_hex(5).upper()
        if await machine.redis.set(code_key(code), sid, nx=True, ex=machine.token_ttl):
            break
    body = f"{band}: risk {snapshot.current_risk}, peak {snapshot.peak_risk}."
    if signals:
        signal = signals[-1]
        quote = " ".join(redact(signal.quote).split())[:120]
        body += f' Evidence (turn {signal.turn_id}): "{quote}".'
    body += f" Reply HANGUP {code}."
    if band == "Review":
        try:
            token = await machine.issue_approval(sid)
        except ValueError:
            pass  # A newer caller turn can make transfer ineligible during notification.
        else:
            body += f" To transfer reply APPROVE {code} {token}."
    await asyncio.to_thread(send_sms, body)


async def transfer_call(machine, sid, token):
    number = phone("SENIOR_PHONE_NUMBER")
    if not await machine.approve_transfer(sid, token, authenticated=True):
        raise ValueError("Invalid approval")
    root = ET.Element("Response")
    ET.SubElement(root, "Dial").text = number
    await asyncio.to_thread(update_call, sid, twiml=ET.tostring(root, encoding="unicode"))


async def hangup_call(machine, sid):
    await machine.close_message(sid)
    await asyncio.to_thread(update_call, sid, status="completed")


@router.post("/sms")
async def sms(request: Request):
    fields = await request.form()
    if fields.get("From") != phone("CAREGIVER_PHONE_NUMBER") or fields.get("To") != phone("TWILIO_PHONE_NUMBER"):
        raise HTTPException(403, "Unrecognized caregiver channel")
    parts = str(fields.get("Body", "")).strip().split()
    command = parts[0].upper() if parts else ""
    response = Response("<Response/>", media_type="application/xml")
    if ((command, len(parts)) not in {("HANGUP", 2), ("APPROVE", 3)}
            or not re.fullmatch("[0-9A-Fa-f]{10}", parts[1])):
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
    except (KeyError, ValueError):
        pass  # Expired, stale or replayed command.
    finally:
        await machine.redis.aclose()
    return response

