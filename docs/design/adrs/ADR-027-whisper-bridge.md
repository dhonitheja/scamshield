# ADR-027: Guardian Whisper bridge behind a flag

Status: Accepted (built, mocked tests only). NOT proven on a live call: ADR-020's spike is still owed.

## Context
IDEA.md section 6: approved calls should stay in a Twilio Conference so ScamShield can whisper to the senior. ADR-020 verified the Conference and Participants API facts from the docs but could not prove the coach leg live. The Dec 24 fallback deadline means the bridge code should exist now, without changing the working `<Dial>` transfer.

## Decision
- `WHISPER_BRIDGE=1` switches `transfer_call` from `<Dial>number</Dial>` to `<Dial><Conference>` in a room named with `uuid4().hex` (no PII). Unset: behavior is unchanged and every new route returns 404 or closes 1008.
- Redis `scamshield:room:<room>` maps the room to the caller's CallSid, with the call-state TTL. It is the only authority for every callback: a room we did not open is ignored.
- Legs are added from signed conference callbacks, in order:
  1. Caller `participant-join` (label `caller`, CallSid must match the room's caller) dials the senior (label `senior`, 30 s ring, `endConferenceOnExit`).
  2. Senior `participant-join` adds the coach (`Coaching=true`, `CallSidToCoach=<senior>`, `To=COACH_SIP_URI?X-Room=<room>`, `TimeLimit` 3600 s).
  Each leg is claimed once with `SET NX`, so a retried callback cannot dial twice.
- The SIP Domain's voice URL `/twilio/whisper` returns ConversationRelay to `/ws/whisper` only for a well-formed `SipHeader_X-Room`, else `<Hangup/>`.
- `/ws/whisper` (signed) resolves the room to the caller. Each final prompt is cleaned (`clean_prompt`: redacted, capped), classified, `verify()`-grounded, and passed to `whisper.decide`; only a fixed `whisper.TEMPLATES` line is spoken. No score or state change. A `dtmf` 9 calls `senior_digit`, which moves the caller back to the relay; `endConferenceOnExit` on the caller then ends the room and drops the senior.
- Failure handling: the coach failing to join, or `COACH_SIP_URI` unset or malformed, leaves the call running. The senior's dial failing at REST, or a `no-answer`/`busy`/`failed`/`canceled` senior leg status, runs `cancel_transfer` and puts the caller back on the screening relay, once (GETDEL on the room key).

## Simplifications (ponytail)
- No whisper queueing while the senior talks: ConversationRelay does not say who is speaking on a mixed conference stream, so `senior_speaking=False`. Code and payment whispers interrupt by policy anyway; the 30 s per-category cooldown bounds the rest. Revisit after the live spike shows what signals exist.
- Each final prompt is classified alone (no turn window), at most 3 in flight per coach socket.
- The spike routes (`coach_spike.py`, `COACH_SPIKE=1`) stay until the live proof is done.

## Unproven (must pass the ADR-020 spike before demo use)
1. The SIP coach leg carries conference audio to ConversationRelay and its TTS back, audible to the senior only.
2. A custom `X-Room` header on the Participants API `To` SIP URI reaches the SIP Domain webhook as `SipHeader_X-Room`.
3. The coach leg's ConversationRelay receives the senior's keypad digits. If not, press 9 needs another source (fallback B in ADR-020).

## Security
Every new endpoint checks the Twilio signature (form or WebSocket) and is under the `/twilio/` or `/ws/` rate limit. Room names are unguessable and hold no PII. Logs carry only `call_ref` and category names. No recording. The model chooses nothing: code picks the template and owns all call control (ADR-001).
