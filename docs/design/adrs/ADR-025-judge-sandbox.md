# ADR-025: Judge sandbox

Status: Accepted (2026-12-19). Requirement: FR-018. Off unless `SANDBOX_ENABLED=1`.

## Context
Judges need to try ScamShield alone. The build-prompt invariant "outbound calls go only to allowlisted numbers" conflicts with a page where anyone types a number. Owner decision (2026-12-19): **operator allowlist** (`SANDBOX_ALLOWLIST`), not SMS self-verification and not dial-in only.

Twilio facts checked 2026-12-19:
- Create a Call accepts `Twiml` ("TwiML instructions for the call Twilio will use without fetching Twiml from url parameter", max 4000 characters) and `TimeLimit` ("The maximum duration of the call in seconds"). Python SDK names `twiml`, `time_limit` confirmed in the installed `CallList.create` signature. https://www.twilio.com/docs/voice/api/call-resource
- ConversationRelay sends `{"type": "dtmf", "digit": "1"}` "when you turn on DTMF detection and the caller presses a key". The `dtmfDetection` attribute name is confirmed; its default (false) came from a summary, so we always set it explicitly. https://www.twilio.com/docs/voice/conversationrelay/websocket-messages, https://www.twilio.com/docs/voice/twiml/connect/conversationrelay

## Decision
- `GET /demo`: static page, no login. Scenario picker, E.164 field, dial-in fallback (the normal screener number). Never shows the allowlist.
- `GET /sandbox/challenge` + `POST /sandbox/call`: browser solves a 16-bit SHA-256 proof of work on a single-use nonce (Redis, 120 s). Then: scenario known, E.164, number on the allowlist (else generic 403), 1 call per number per hour (hashed number key), global hourly cap `SANDBOX_HOURLY_CAP` (default 10; a refused request releases its per-number lock). Rate limit 10/min on `/sandbox/`, 30/min on `/demo`.
- The call: `calls.create(to, from_, twiml, time_limit=180)` with `<Connect><ConversationRelay url=/ws/sandbox dtmfDetection="true">` and a `scenario` parameter.
- `/ws/sandbox` (signature-checked): a **fully scripted** scammer, no model. Opens with a demo disclosure, plays fixed lines; a line's known category goes through `whisper.decide`, and a labelled "Guardian, for you only" template plays. Pressing 9 ends it with a safe message. Always ends with "This was a ScamShield demo..." and one summary SMS to the judge (allowlisted number only). Judge speech is never read beyond "a final turn happened", never stored or logged. Silence advances the script; 180 s hard stop in code too.
- Scripts never ask for real data ("make one up and read it to me").

## Limitations
- Whispers are spoken in the same leg (the scammer would hear them in real life). Moves to the coach leg once ADR-020 is proven.
- Also fixed here: `/twilio/voice` and the press-9 re-bridge TwiML now set `dtmfDetection="true"`; before this the keypad safe-word challenge could not receive digits in a live call.

## STRIDE
- Spoofing: only allowlisted numbers are called; signature check on the socket.
- Tampering: script and templates are constants; the judge cannot steer content.
- Repudiation: `event=sandbox_call call_ref=...` logged per call.
- Information disclosure: no transcript, no stored numbers (hashed keys), allowlist never revealed.
- Denial of service / spend: proof of work, per-number and hourly caps, rate limits, 180 s time limit, opt-in flag.
- Elevation: no model, no call control beyond ending its own call.
