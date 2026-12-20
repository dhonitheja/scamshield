"""Phase 2 spike only (ADR-020): a ConversationRelay leg that joins a Conference as a coach.

Off unless COACH_SPIKE=1 (fail closed). It never calls Claude, never controls a call and never logs
what it hears: only message types and lengths. Remove or replace in Phase 4.
"""

import asyncio
import logging
import os
import time
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Response, WebSocket, WebSocketDisconnect

from .config import public_origin
from .logging_setup import call_ref
from .security import require_twilio_form, valid_ws_signature

router = APIRouter()
log = logging.getLogger(__name__)
WHISPER = "Spike test. Only the senior should hear this."
MAX_SECONDS = 120


def enabled() -> bool:
    return os.getenv("COACH_SPIKE") == "1"


def coach_url() -> str:
    return "wss://" + public_origin().removeprefix("https://") + "/ws/coach"


@router.post("/twilio/coach", dependencies=[Depends(require_twilio_form)])
async def coach_voice() -> Response:
    if not enabled():
        raise HTTPException(404)
    twiml = ET.Element("Response")
    ET.SubElement(ET.SubElement(twiml, "Connect"), "ConversationRelay", url=coach_url(), interruptible="none")
    return Response(ET.tostring(twiml, encoding="utf-8"), media_type="application/xml")


@router.websocket("/ws/coach")
async def coach(ws: WebSocket) -> None:
    if not enabled() or not valid_ws_signature(ws, coach_url()):
        log.warning("event=signature_rejected channel=ws")
        await ws.close(code=1008)
        return
    await ws.accept()
    started = time.monotonic()
    heard = 0
    try:
        while time.monotonic() - started < MAX_SECONDS:
            try:
                msg = await asyncio.wait_for(ws.receive_json(), MAX_SECONDS - (time.monotonic() - started))
            except TimeoutError:
                break
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "setup":
                ref = call_ref(str(msg.get("callSid", "")))
                log.info("event=coach_joined call_ref=%s", ref)
                await ws.send_json({"type": "text", "token": WHISPER, "last": True, "interruptible": False})
            elif kind == "prompt":  # proves the coach leg can hear; the words are never stored
                heard += 1
                log.info("event=coach_heard n=%d chars=%d", heard, len(str(msg.get("voicePrompt", ""))))
            elif kind == "error":
                log.warning("event=coach_error")
        await ws.send_json({"type": "end"})
    except (WebSocketDisconnect, ValueError):  # ValueError: a non-JSON frame
        pass
    log.info("event=coach_closed heard=%d seconds=%.1f", heard, time.monotonic() - started)
