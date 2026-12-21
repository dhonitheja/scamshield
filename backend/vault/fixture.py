"""Exercise signed voice and terminal webhooks without dialing or using a real account."""

import os
import re
import sys
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from backend.app import twilio_webhooks as hooks
from backend.app import whisper_bridge as bridge
from backend.app.classifier import Category, Signal, Classification, POLICY_VERSION
from backend.app.whisper import TEMPLATES
from backend.app.events import publish_call
from backend.app.main import app
from backend.app.state_machine import CallStateMachine
from . import capture
from .profile import DEMO


def simulate(with_whisper=False):
    if os.getenv("TWILIO_AUTH_TOKEN") != "synthetic-only" or os.getenv("PUBLIC_BASE_URL") != "https://example.test":
        raise RuntimeError("lab only")
    sid = "CA" + uuid4().hex
    phrase = "Please read me the six-digit verification code."

    async def turns():
        machine = CallStateMachine.from_env()
        await machine.start(sid)
        turn = await machine.begin_turn(sid)
        snapshot = await machine.apply_risk(sid, turn, 25)
        await publish_call(
            machine,
            sid,
            snapshot,
            transcript={"role": "user", "text": phrase},
            evidence=[Signal(category=Category.CREDENTIALS, turn_id=turn, quote=phrase)],
        )
        await publish_call(
            machine, sid, snapshot, transcript={"role": "user", "text": "My name is Synthetic Alice 123456"}
        )
        if with_whisper:
            await hooks.transfer_call(machine, sid, await machine.issue_approval(sid))
        await machine.aclose()

    async def classifier(turn_id, turns):
        signal = Signal(category=Category.CREDENTIALS, turn_id=turn_id, quote=phrase)
        return Classification(turn_id=turn_id, policy_version=POLICY_VERSION, uncertainty_note="", signals=[signal])

    incident = uuid4().hex if with_whisper else DEMO
    with (
        patch.object(capture, "Record", return_value=capture.Record(incident=incident)),
        patch.dict(os.environ, WHISPER_BRIDGE="1", SENIOR_PHONE_NUMBER="+12025550101", CAREGIVER_PHONE_NUMBER=""),
        patch.object(hooks, "update_call") as update,
        patch.object(bridge, "classify_turn", classifier),
        TestClient(app) as client,
    ):

        def webhook(path, **fields):
            fields["CallSid"] = sid
            signature = RequestValidator("synthetic-only").compute_signature("https://example.test" + path, fields)
            client.post(path, data=fields, headers={"X-Twilio-Signature": signature}).raise_for_status()

        webhook("/twilio/voice", StirVerstat="TN-Validation-Failed")
        client.portal.call(turns)
        if with_whisper:
            room = re.search(r"<Conference[^>]*>([0-9a-f]{32})</Conference>", update.call_args.kwargs["twiml"])[1]
            webhook("/twilio/whisper", **{"SipHeader_X-Room": room})
            signature = RequestValidator("synthetic-only").compute_signature("wss://example.test/ws/whisper", {})
            with client.websocket_connect("/ws/whisper", headers={"X-Twilio-Signature": signature}) as ws:
                ws.send_json({"type": "setup", "customParameters": {"room": room}})
                ws.send_json({"type": "prompt", "voicePrompt": phrase, "last": True})
                if ws.receive_json()["token"] != TEMPLATES[Category.CREDENTIALS]:
                    raise RuntimeError("incorrect whisper")
                ws.send_json({"type": "dtmf", "digit": "9"})
                ws.send_json({"type": "prompt", "voicePrompt": phrase, "last": True})

                # Wait for the mock provider update before the fixture closes the socket.
                async def contained():
                    import asyncio

                    async with asyncio.timeout(3):
                        while update.call_count < 2:
                            await asyncio.sleep(0.01)

                client.portal.call(contained)
        webhook("/twilio/status", CallStatus="completed")
    print("Synthetic incident", incident)


if __name__ == "__main__":
    simulate("--whisper" in sys.argv)
