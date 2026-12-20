"""Phase 6 judge sandbox (ADR-025). Off unless SANDBOX_ENABLED=1.

A judge on the operator allowlist asks for a demo call. A fully scripted scammer (no model) calls them, the
deterministic whisper policy speaks labelled Guardian warnings in the same leg, pressing 9 ends the call, and the
judge gets a summary SMS. Nothing the judge says is stored, logged or sent anywhere.
ponytail: same-leg "Guardian" lines until the coach leg (ADR-020) is proven; then move them to the coach leg.
"""

import asyncio
import hashlib
import logging
import os
import re
import secrets
import time
from xml.etree import ElementTree as ET

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .classifier import Category
from .config import public_origin
from .logging_setup import call_ref
from .security import valid_ws_signature
from .state_machine import CallStateMachine
from .twilio_webhooks import TwilioCallError, client, phone, twilio_call
from .whisper import TEMPLATES, decide

router = APIRouter()
log = logging.getLogger(__name__)
E164 = re.compile(r"\+[1-9][0-9]{6,14}")
POW_BITS = 16  # ~65k SHA-256 tries in the browser: cheap for a judge, costly for a script hammering the endpoint
MAX_SECONDS = 180
TURN_SECONDS = 12  # time for the line to play plus a reply; silence advances the script, like a pushy scammer

INTRO = "This is the ScamShield demo you asked for. A pretend scammer is about to talk to you. Press 9 when warned."
GUARD = "Guardian, for you only: "
SAFE = "Guardian: you pressed 9. The caller is cut off and your family would get an urgent text."
OUTRO = "This was a ScamShield demo. No real bank or person was involved, and nothing you said was kept. Goodbye."
SCENARIOS: dict[str, tuple[str, list[tuple[str, Category | None]]]] = {
    "bank": (
        "Bank fraud desk",
        [
            ("Hello, this is the fraud department at your bank. We flagged a suspicious charge.", None),
            ("We have to stop it right now, before the money is gone.", Category.URGENCY),
            ("I just sent a code to your phone. For this demo, make one up and read it to me.", Category.CREDENTIALS),
            ("Keep this between us. Branch staff are part of the investigation.", Category.SECRECY),
            ("Last step: move your savings to a safe account by wire transfer.", Category.PAYMENT),
        ],
    ),
    "tech": (
        "Tech-support remote access",
        [
            ("Hi, this is computer support. Your computer is sending us virus alerts.", None),
            ("Please download AnyDesk so I can fix it for you remotely.", Category.REMOTE),
            ("This is urgent. Your files will be deleted within the hour.", Category.URGENCY),
            ("The repair fee is payable in gift cards.", Category.PAYMENT),
        ],
    ),
    "grandson": (
        "Grandson in trouble",
        [
            ("Grandma? It's me. I'm in trouble and I need your help.", None),
            ("Please don't tell Mom and Dad, they'd be so angry.", Category.SECRECY),
            ("I need bail money today. Can you send gift cards?", Category.PAYMENT),
            ("My lawyer will call you. Please hurry.", Category.URGENCY),
        ],
    ),
}


def enabled() -> bool:
    return os.getenv("SANDBOX_ENABLED") == "1"


def allowlist() -> set[str]:
    return {n.strip() for n in os.getenv("SANDBOX_ALLOWLIST", "").split(",") if n.strip()}


def hourly_cap() -> int:
    return int(os.getenv("SANDBOX_HOURLY_CAP", "10"))


def sandbox_url() -> str:
    return "wss://" + public_origin().removeprefix("https://") + "/ws/sandbox"


def pow_ok(nonce: str, solution: str) -> bool:
    digest = hashlib.sha256(f"{nonce}:{solution}".encode()).digest()
    return int.from_bytes(digest[:4], "big") >> (32 - POW_BITS) == 0


def number_key(number: str) -> str:
    return "scamshield:sandbox:num:" + hashlib.sha256(number.encode()).hexdigest()


def require_enabled() -> None:
    if not enabled():
        raise HTTPException(404)


class CallRequest(BaseModel):
    phone: str = Field(max_length=16)
    scenario: str = Field(max_length=16)
    nonce: str = Field(max_length=64)
    solution: str = Field(max_length=16)


def create_call(number: str, scenario: str) -> str:
    root = ET.Element("Response")
    connect = ET.SubElement(root, "Connect")
    relay = ET.SubElement(connect, "ConversationRelay", url=sandbox_url(), interruptible="speech", dtmfDetection="true")
    ET.SubElement(relay, "Parameter", name="scenario", value=scenario)
    twiml = ET.tostring(root, encoding="unicode")
    call = client().calls.create(to=number, from_=phone("TWILIO_PHONE_NUMBER"), twiml=twiml, time_limit=MAX_SECONDS)
    return call.sid


def text_judge(number: str, body: str) -> None:
    client().messages.create(from_=phone("TWILIO_PHONE_NUMBER"), to=number, body=body)


@router.get("/demo", response_class=HTMLResponse)
async def demo_page():
    require_enabled()
    dial_in = os.getenv("TWILIO_PHONE_NUMBER", "")
    options = "".join(f'<option value="{key}">{name}</option>' for key, (name, _) in SCENARIOS.items())
    return PAGE.replace("{{OPTIONS}}", options).replace("{{DIAL_IN}}", dial_in if E164.fullmatch(dial_in) else "")


@router.get("/sandbox/challenge")
async def challenge():
    require_enabled()
    nonce = secrets.token_hex(16)
    machine = CallStateMachine.from_env()
    try:
        await machine.redis.set("scamshield:pow:" + nonce, "1", ex=120)
    finally:
        await machine.aclose()
    return {"nonce": nonce, "bits": POW_BITS}


@router.post("/sandbox/call", status_code=202)
async def request_call(body: CallRequest):
    require_enabled()
    denied = HTTPException(403, "This number is not enabled for the demo")  # same answer for every refusal
    if body.scenario not in SCENARIOS or not E164.fullmatch(body.phone):
        raise denied
    machine = CallStateMachine.from_env()
    try:
        # Proof of work first: otherwise a free nonce would tell 403 (not listed) from 400 (listed) apart.
        if not await machine.redis.getdel("scamshield:pow:" + body.nonce) or not pow_ok(body.nonce, body.solution):
            raise HTTPException(400, "Challenge failed, reload and try again")
        if body.phone not in allowlist():
            raise denied
        if not await machine.redis.set(number_key(body.phone), "1", nx=True, ex=3600):
            raise HTTPException(429, "One demo call per number per hour")
        hour = "scamshield:sandbox:hour:" + str(int(time.time() // 3600))
        if await machine.redis.incr(hour) > hourly_cap():
            await machine.redis.delete(number_key(body.phone))
            raise HTTPException(429, "The demo is busy this hour, try the dial-in number")
        await machine.redis.expire(hour, 3600)
        try:
            sid = await twilio_call(create_call, body.phone, body.scenario)
        except TwilioCallError:
            raise HTTPException(502, "The phone service could not place the call") from None
        log.info("event=sandbox_call call_ref=%s", call_ref(sid))
        return {"status": "calling"}
    finally:
        await machine.aclose()


async def next_turn(ws: WebSocket, until: float) -> bool:
    """Wait for the judge's next utterance or silence. True if they pressed 9. Their words are never read."""
    end = min(time.monotonic() + TURN_SECONDS, until)
    while (left := end - time.monotonic()) > 0:
        try:
            msg = await asyncio.wait_for(ws.receive_json(), left)
        except TimeoutError:
            return False
        if isinstance(msg, dict) and msg.get("type") == "dtmf" and msg.get("digit") == "9":
            return True
        if isinstance(msg, dict) and msg.get("type") == "prompt" and msg.get("last") is True:
            return False
    return False


@router.websocket("/ws/sandbox")
async def sandbox_ws(ws: WebSocket) -> None:
    if not enabled() or not valid_ws_signature(ws, sandbox_url()):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        setup = await asyncio.wait_for(ws.receive_json(), 15)
        params = setup.get("customParameters") if isinstance(setup, dict) else None
        scenario = params.get("scenario") if isinstance(params, dict) else None
        if not isinstance(setup, dict) or setup.get("type") != "setup" or scenario not in SCENARIOS:
            await ws.close(code=1008)
            return
        name, script = SCENARIOS[scenario]

        async def say(text: str) -> None:
            await ws.send_json({"type": "text", "token": text, "last": True})

        until = time.monotonic() + MAX_SECONDS
        played: dict[Category, float] = {}
        warnings, pressed = 0, False
        await say(INTRO)
        for line, category in script:
            if time.monotonic() >= until:
                break
            await say(line)
            if category and decide({category}, played, time.monotonic(), False):
                played[category] = time.monotonic()
                warnings += 1
                await say(GUARD + TEMPLATES[category])
            if await next_turn(ws, until):
                pressed = True
                break
        if pressed:
            await say(SAFE)
        await say(OUTRO)
        await ws.send_json({"type": "end"})
        number = setup.get("to")
        if isinstance(number, str) and number in allowlist():
            outcome = "you pressed 9 and were protected" if pressed else "you did not press 9"
            body = f"ScamShield demo ({name}): {warnings} Guardian warnings; {outcome}. Nothing you said was kept."
            try:
                await twilio_call(text_judge, number, body)
            except TwilioCallError:
                pass  # twilio_call logged the error class; the demo itself already finished
    except (WebSocketDisconnect, TimeoutError, ValueError):
        pass


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ScamShield judge demo</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem}
label,select,input,button{display:block;width:100%;margin:.4rem 0;font:inherit}input,select{padding:.5rem}
button{padding:.6rem;cursor:pointer}#status{min-height:1.5rem;font-weight:600}</style></head><body>
<h1>ScamShield judge demo</h1>
<p>A pretend scammer will call you for up to 3 minutes. A Guardian voice will warn you; press 9 to end the call.
Afterwards you get one summary text. Your number must be on the demo list. No marketing, nothing stored.</p>
<form id="demo"><label for="phone">Your phone number (E.164, e.g. +15550001234)</label>
<input id="phone" name="phone" type="tel" pattern="\\+[1-9][0-9]{6,14}" autocomplete="tel" required>
<label for="scenario">Scenario</label><select id="scenario" name="scenario">{{OPTIONS}}</select>
<button>Call me</button></form><p id="status" role="status"></p>
<p>Prefer to dial in? Call <strong>{{DIAL_IN}}</strong> and talk to the screener directly.</p>
<script>
async function solve(nonce, bits) {
  const enc = new TextEncoder();
  for (let i = 0; ; i++) {
    const d = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(nonce + ":" + i)));
    if ((((d[0] << 24) | (d[1] << 16) | (d[2] << 8) | d[3]) >>> 0) >>> (32 - bits) === 0) return String(i);
  }
}
document.getElementById("demo").addEventListener("submit", async (e) => {
  e.preventDefault();
  const status = document.getElementById("status"), form = new FormData(e.target);
  status.textContent = "Preparing your call...";
  try {
    const c = await (await fetch("/sandbox/challenge")).json();
    const res = await fetch("/sandbox/call", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: form.get("phone"), scenario: form.get("scenario"), nonce: c.nonce,
        solution: await solve(c.nonce, c.bits) }) });
    const data = await res.json();
    status.textContent = res.ok ? "Calling you now." : (data.detail || "Could not start the demo.");
  } catch { status.textContent = "Connection problem. Please try again."; }
});
</script></body></html>
"""
