"""Single supervised Guardian Whisper test. Only use with two consenting phones and an isolated test server."""

import asyncio
import os
import time
import uuid
import sys

from dotenv import load_dotenv
from backend.app import whisper_bridge as bridge
from backend.app.state_machine import CallStateMachine
from backend.app import twilio_webhooks as hooks


def dial_participant(client, room, label, source, destination):
    """Join by opaque conference name without constructing executable TwiML."""
    if not bridge.ROOM_RE.fullmatch(room) or label not in ("caller", "senior"):
        raise ValueError("invalid conference participant")
    participant = client.conferences(room).participants.create(
        from_=source,
        to=destination,
        label=label,
        beep="true",
        end_conference_on_exit=True,
        start_conference_on_enter=True,
        timeout=20,
        time_limit=85,
    )
    return participant.call_sid


async def run(*, laptop=None, live=False):
    load_dotenv(".env", override=True)
    os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/0"
    c = hooks.client()
    me, caller, senior = [hooks.phone(k + "_PHONE_NUMBER") for k in ("TWILIO", "CAREGIVER", "SENIOR")]
    if len({me, caller, senior}) != 3 or not bridge.enabled():
        raise ValueError("configuration")
    model = os.getenv("ANTHROPIC_CLASSIFIER_MODEL") or os.getenv("ANTHROPIC_MODEL")
    if not model or model.startswith("changeme"):
        raise ValueError("configure the classifier before dialing")
    if laptop is not None:
        if not isinstance(laptop, uuid.UUID):
            raise ValueError("invalid laptop identity")
        caller = "client:guardian_" + laptop.hex
    for number in (senior,) if laptop else (caller, senior):
        rate = c.pricing.v2.voice.numbers(number).fetch()
        if rate.iso_country != "US" or rate.price_unit != "USD" or not rate.outbound_call_prices:
            raise ValueError("destination")
        if not all(0 <= float(p["current_price"]) <= 0.02 for p in rate.outbound_call_prices):
            raise ValueError("rate")
    machine = CallStateMachine.from_env()
    room = uuid.uuid4().hex
    destination = bridge.coach_destination(room)
    if not destination or not destination["to"].startswith("app:"):
        raise ValueError("direct TwiML app required")
    app = c.applications(os.environ["COACH_APP_SID"]).fetch()
    if app.voice_url != os.environ["PUBLIC_BASE_URL"] + "/twilio/whisper" or app.voice_method != "POST":
        raise ValueError("unexpected app webhook")
    key = hooks.ROOM_PREFIX + room
    legs = []
    try:
        await machine.redis.ping()
        if not live:
            print("Preflight passed. No calls.")
            return
        for label, number in (("caller", caller), ("senior", senior)):
            legs.append(dial_participant(c, room, label, me, number))
            print(label, "dialed", flush=True)
        sid = legs[0]
        await machine.start(sid)
        await machine.apply_risk(sid, await machine.begin_turn(sid), 0)
        token = await machine.issue_approval(sid)
        if not await machine.approve_transfer(sid, token, authenticated=True):
            raise ValueError("test approval")
        await machine.redis.set(key, sid, ex=100)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            rooms = c.conferences.list(friendly_name=room, status="in-progress", limit=1)
            if rooms and {p.call_sid for p in rooms[0].participants.list()} == set(legs):
                break
            await asyncio.sleep(1)
        else:
            print("Both endpoints did not join")
            return
        print("Both joined", flush=True)
        coach = c.conferences(rooms[0].sid).participants.create(
            from_=me,
            **destination,
            label="coach",
            coaching=True,
            call_sid_to_coach=legs[1],
            beep="false",
            timeout=12,
            time_limit=55,
        )
        legs.append(coach.call_sid)
        deadline = time.monotonic() + 53
        last = None
        while time.monotonic() < deadline:
            status = c.calls(legs[-1]).fetch().status
            if last != status:
                print("coach", status, flush=True)
                last = status
            if status in ("failed", "completed", "busy", "no-answer", "canceled"):
                break
            await asyncio.sleep(2)
        print("state", (await machine.snapshot(sid)).state)
    finally:
        for leg in reversed(legs):
            try:
                if c.calls(leg).fetch().status in ("queued", "ringing", "in-progress", "initiated"):
                    c.calls(leg).update(status="completed")
            except Exception:
                print("Check leg closure")
        await machine.redis.delete(key)
        await machine.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(run(live=sys.argv[1:] == ["--live"]))
    except Exception as exc:
        print(type(exc).__name__, getattr(exc, "code", None))
        sys.exit(1)
