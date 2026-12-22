import asyncio
from xml.etree import ElementTree as ET

from fastapi import Depends, Request
from backend.app.main import app as backend
from backend.app import whisper_bridge as bridge
from backend.app.security import require_twilio_form
from starlette.responses import Response


@backend.post("/twilio/test-caller", dependencies=[Depends(require_twilio_form)])
async def test_caller(request: Request, room: str):
    root = ET.Element("Response")
    sid = (await request.form()).get("CallSid")
    if bridge.senior_media.enabled() and bridge.ROOM_RE.fullmatch(room) and sid:
        machine = bridge.CallStateMachine.from_env()
        try:
            for _ in range(10):
                if await bridge.caller_for(machine, room) == sid:
                    ET.SubElement(
                        bridge.hooks.conference_dial(root, room),
                        "Conference",
                        participantLabel="caller",
                        endConferenceOnExit="true",
                        startConferenceOnEnter="true",
                        beep="true",
                    ).text = room
                    break
                await asyncio.sleep(0.1)
        finally:
            await machine.aclose()
    ET.SubElement(root, "Hangup")
    return Response(ET.tostring(root), media_type="application/xml")


async def app(scope, receive, send):
    if scope["type"] == "lifespan" or scope.get("path") in (
        "/readyz",
        "/twilio/whisper",
        "/twilio/senior-leg",
        "/twilio/conference-exit",
        "/twilio/test-caller",
        "/ws/whisper",
        "/ws/relay",
        "/ws/senior-media",
    ):
        await backend(scope, receive, send)
    elif scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
    else:
        await Response(status_code=404)(scope, receive, send)
