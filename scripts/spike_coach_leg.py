"""Phase 2 spike: can an AI leg coach the senior inside a Twilio Conference? See ADR-020.

Dry run by default (prints the plan, places no call). `--live` places REAL calls and costs money.
Env only, no secrets in code: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER,
SPIKE_ALLOWLIST (comma-separated E.164), SPIKE_CALLER, SPIKE_SENIOR, SPIKE_COACH_TO
(a sip: URI whose Twilio SIP Domain voice URL returns <Connect><ConversationRelay>, or a plain number).
"""

import os
import sys
import time
import uuid

MAX_SECONDS = 180  # every spike call has a hard cap


def main(live: bool) -> None:
    caller, senior, coach_to = (os.environ[k] for k in ("SPIKE_CALLER", "SPIKE_SENIOR", "SPIKE_COACH_TO"))
    allow = {n.strip() for n in os.environ["SPIKE_ALLOWLIST"].split(",") if n.strip()}
    for number in (caller, senior):
        if number not in allow:
            sys.exit(f"refusing: {number} is not in SPIKE_ALLOWLIST")
    room = f"spike-{uuid.uuid4()}"  # opaque, no PII
    twiml = (
        "<Response><Dial><Conference participantLabel='{}' beep='false' endConferenceOnExit='true' "
        f"startConferenceOnEnter='true'>{room}</Conference></Dial></Response>"
    )
    print(f"room={room}\n1. call caller+senior into the room\n2. add coach leg to {coach_to}, coaching the senior leg")
    if not live:
        return print("dry run: no calls placed (use --live)")
    from twilio.rest import Client

    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    me = os.environ["TWILIO_PHONE_NUMBER"]
    legs = {
        # nosemgrep: python.twilio.security.twiml-injection.twiml-injection -- label is the constant 'caller' or 'senior'
        label: client.calls.create(to=to, from_=me, twiml=twiml.format(label), time_limit=MAX_SECONDS)
        for label, to in (("caller", caller), ("senior", senior))
    }
    conference = None
    for _ in range(60):  # wait for both to answer
        found = client.conferences.list(friendly_name=room, status="in-progress", limit=1)
        if found and len(found[0].participants.list()) >= 2:
            conference = found[0]
            break
        time.sleep(1)
    if conference is None:
        sys.exit("conference never reached 2 participants")
    started = time.monotonic()
    coach = client.conferences(conference.sid).participants.create(
        from_=me,
        to=coach_to,
        label="coach",
        coaching=True,
        call_sid_to_coach=legs["senior"].sid,
        muted=False,
        end_conference_on_exit=False,
        start_conference_on_enter=False,
        time_limit=MAX_SECONDS,
    )
    print(f"coach leg {coach.call_sid} created after {time.monotonic() - started:.2f}s; verify by ear who hears what")


if __name__ == "__main__":
    main("--live" in sys.argv)
