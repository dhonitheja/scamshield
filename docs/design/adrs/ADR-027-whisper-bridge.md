# ADR-027: Guardian Whisper bridge behind a flag

Status: Partial live validation. Two independent phones confirmed private warning playback and senior exit. Caller redirection still requires live verification.

## Senior keypad relay

For a supervised test set `SENIOR_MEDIA_BRIDGE=1`, `WHISPER_BRIDGE=1` and a valid `COACH_APP_SID` in the backend and test harness. Restart the server. The media flag defaults off. Get consent before use. Disable traffic inspection, command capture and access logs. Never record stream payloads or log the link tickets.

Workers subscribe to a new random channel per connection before claiming a room and role in Redis. A six-second lease renews every second. A transaction checks ownership before renewal or removal. The media sockets stay on their original workers. Pub/Sub carries only transient frames and a stop signal. The application writes no audio to Redis keys or streams. Missing frames are dropped. The relay closes if the peer changes, its lease expires, the room mapping disappears or Redis stops responding. A missing initial peer has 45 seconds to join. The offline [two-process check](../../DEPLOY.md#offline-media-test) verifies this architecture without live calls.

The relay pairs two signed bidirectional [Twilio Media Streams](https://www.twilio.com/docs/voice/media-streams) at `/ws/senior-media`. A short-lived, single-use ticket binds each connection to its call ID, role and approved room. The conference coach targets the conference side of the pair. Only the phone side can send the containment command. The app stops forwarding audio and closes the senior connection on 9. The caller's risk lock persists if Twilio cannot redirect the caller.

In the two-device trial the senior alone heard the warning. The senior reported disconnection after pressing 9. The backend recorded the keypad event and entered containment. Twilio returned HTTP 400 on both REST redirect attempts.

The revised senior path closes the phone stream and locks the caller into containment. It stores a 60-second authorization bound to the room and caller, then closes the conference stream. Twilio's signed Dial action posts to `/twilio/conference-exit`. This callback consumes the authorization independently of conference cleanup and checks the caller's current state. Ordinary exits, mismatches and replays hang up. A returning containment relay cannot create a new screening session if the original state has expired. The caregiver action still uses a REST redirect.

The revised handoff has passed offline tests. Follow the [deployment checks](../../DEPLOY.md) before treating it as live-verified.

## Supervised test, 2026-12-21 UTC

Two phones joined the conference. Twilio treated the same-domain SIP URI as a registered endpoint and returned [32009](https://www.twilio.com/docs/api/errors/32009). The SIP webhook never ran. Keep SIP authentication in place.

The next call used [a direct TwiML app participant](https://www.twilio.com/en-us/changelog/added-support-of-adding-a-twiml-app-directly-to-a-conference). The app received the room and ConversationRelay delivered speech. The classifier returned a model error. After replacing the placeholder model, a synthetic prompt through the signed public webhook and socket returned the approved verification-code warning. This does not establish who heard audio on a phone.

Run `python -m scripts.guardian_live` for preflight. Only use `--live` with the two consenting test phones, a verified budget and the isolated test server in `scripts/coach_test_app.py`. Disable caregiver SMS on that server. The harness creates an approved test room, bypassing inbound screening and caregiver approval delivery. It limits each phone to 85 seconds and the coach to 55 seconds. It does not track cumulative spend. Stop the temporary tunnel and test server after testing.

## Context
The third live call delivered five final prompts and sent a credentials warning. No keypad event reached the coach. Both numbers were on one handset, so senior-only playback and keypad routing remain unverified. Use two independent audio endpoints without merging calls for the next test. Direct-app warnings advise hanging up until keypad routing is verified. Hanging up ends the conversation and does not establish permanent containment. The caregiver can still use dashboard Contain during a transfer.

IDEA.md section 6: approved calls should stay in a Twilio Conference so ScamShield can whisper to the senior. ADR-020 verified the Conference and Participants API facts from the docs but could not prove the coach leg live. The Dec 24 fallback deadline means the bridge code should exist now, without changing the working `<Dial>` transfer.

## Decision
- `WHISPER_BRIDGE=1` switches `transfer_call` from `<Dial>number</Dial>` to `<Dial><Conference>` in a room named with `uuid4().hex` (no PII). Unset: behavior is unchanged and every new route returns 404 or closes 1008.
- Redis `scamshield:room:<room>` maps the room to the caller's CallSid, with the call-state TTL. It is the only authority for every callback: a room we did not open is ignored.
- Legs are added from signed conference callbacks, in order:
  1. Caller `participant-join` (label `caller`, CallSid must match the room's caller) dials the senior (label `senior`, 30 s ring, `endConferenceOnExit`).
  2. Senior `participant-join` adds the coach with `Coaching=true`, `CallSidToCoach=<senior>` and a 3600-second limit. Set `COACH_APP_SID` to use `app:<SID>?coachRoom=<room>` and configure the app to POST to `/twilio/whisper`. Only the SIP alternative uses `X-Room`.
  Each leg is claimed once with `SET NX`, so a retried callback cannot dial twice.
- The signed webhook starts ConversationRelay only when `coachRoom` (app) or `SipHeader_X-Room` (SIP) maps to a call still in `APPROVED_TRANSFER`. Unknown, expired or inactive rooms get `<Hangup/>`. Conference joins and coach socket setup repeat the state check.
- Containment locks out further transfers even if Twilio fails to confirm the redirect. In that case the dashboard action returns 502, or a senior-initiated alert warns the caregiver that the senior may still be connected. Use Hang up and verify the connection before assuming the senior has left.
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
