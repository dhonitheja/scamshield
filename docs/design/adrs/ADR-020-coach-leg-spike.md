# ADR-020: Guardian Whisper coach-leg spike (Phase 2 gate)

Status: Proposed. Docs verified 2026-12-18; live proof NOT done (needs owner approval for real calls).

## Question
Can an AI leg connected to ConversationRelay speak privately to the senior inside a Conference, so the caller never hears it?

## Verified in official docs (read 2026-12-18)
Sources:
- https://www.twilio.com/docs/voice/twiml/conference (modified 2026-06-22)
- https://www.twilio.com/docs/voice/api/conference-participant-resource (modified 2026-06-22)
- https://www.twilio.com/docs/voice/twiml/connect/conversationrelay (modified 2026-12-04)
- https://www.twilio.com/docs/voice/conversationrelay/websocket-messages (modified 2026-11-18)

Caveat: the fetch tool returned only the first ~40k characters of the long pages verbatim; the remainder was a model summary. Items marked (summary) need a manual re-read of the page before they are relied on.

| Fact | Source |
|---|---|
| `<Conference coach="CA...">`: accepts the SID of a call "currently connected to an in-progress conference". A SID that does not exist or has left fails to the action URL with error **13240**. | TwiML Conference |
| Participants API create: `Coaching` (bool; "If true, call_sid_to_coach must be defined"), `CallSidToCoach` (`^CA[0-9a-fA-F]{32}$`), `Muted`, `Label`, `StartConferenceOnEnter`, `EndConferenceOnExit`, `Timeout` 5-600, `TimeLimit`, `StatusCallback(Event)`. "The coached participant is the only one who can hear the coaching participant." | Participants API |
| Conference status callbacks: `join`, `leave`, `mute`, `hold`, `modify` (includes `Coaching`), `speaker`, `announcement`, `start`, `end`; callback param `Coaching` true/false. | TwiML Conference |
| `participantLabel` unique per conference, max 128 chars; duplicate raises 16025. Max 250 participants. | TwiML Conference |
| DELETE `.../Conferences/{ConferenceSid}/Participants/{CallSid or Label}.json` removes a participant (used for "press 9" removing the senior). | Participants API |
| Create participant is limited to 1 call per second per account by default (up to 30 with a business profile); inbound and `<Dial>` calls are not limited. | Participants API |
| ConversationRelay `text` token is "played to the caller"; `dtmf` message `{"type":"dtmf","digit":"1"}` needs `dtmfDetection`; `end` returns control to Twilio, with `handoffData` sent to the `<Connect>` action callback. | CR pages |
| Update participant (Coaching, CallSidToCoach, Muted, Hold) (summary) | Participants API |

## NOT stated in the docs (open risks)
1. Whether a `<Connect><ConversationRelay>` leg can also be a Conference participant. Neither CR page mentions Conference. `<Connect>` appears to end the leg's TwiML flow.
2. Who hears the coach's TTS beyond "the coached participant is the only one who can hear the coaching participant".
3. Whether the coach hears the caller and the senior (needed for the scorer to keep running on the bridged call without recording).
4. Coaching error codes other than 13240.
5. Latency of coach join.

## Hypothesis to prove (spike)
Create the coach participant with `To` = a `sip:` URI on our own Twilio SIP Domain. The SIP Domain's voice URL returns `<Connect><ConversationRelay url=wss://.../ws/coach>`. The participant leg then terminates at a call that is running ConversationRelay, so the conference's audio reaches CR (STT) and CR's TTS goes back into the conference as the coach, audible only to the coached senior leg.
This is unverified. If the SIP hop does not carry audio both ways, try Media Streams on the senior leg for hearing, plus a plain-number coach leg for speaking.

## Spike plan (`scripts/spike_coach_leg.py`)
Dry run by default; `--live` places real calls. Needs, set by the owner: a SIP Domain with the voice URL above (console), `COACH_SPIKE=1` in the backend env (routes `/twilio/coach` and `/ws/coach` in `backend/app/coach_spike.py`, off by default, signed, log only message types and lengths), two allowlisted phones, test budget. Hard cap 180 s per call, allowlist enforced in the script, secrets from env only.
Measure: (a) does the senior hear the coach and the caller not; (b) does the coach hear both; (c) join latency; (d) press-9 removal via DELETE; (e) behavior when the coach leg fails (call must continue).

## Fallbacks (decide after the spike)
- A: Media Streams (`<Start><Stream>`) on the senior leg for hearing (not recording; audio is processed and discarded), plus a plain coach leg for speaking.
- B: No live coach. A visible on-screen and SMS-to-senior whisper, plus the caregiver's press-9-equivalent. Judge demo labels the second leg clearly.
- Deadline: fallback decided by Dec 24 (IDEA.md section 6).

## Fallback B built (2026-12-20, insurance; the spike is still the preferred path)
- Without a coach leg nothing listens after a cold `<Dial>`, so there is no live whisper. Instead, with `SENIOR_TRANSFER_SMS=1`, `transfer_call` texts the senior one fixed line as the transfer starts (`SENIOR_NOTICE`, chosen by band: REVIEW-level risk or clear). Never in bridge mode, never caller text, best effort (a send failure never undoes the transfer).
- The caregiver's press-9-equivalent: dashboard **Contain** (`POST /api/calls/{sid}/contain`, bearer `DASHBOARD_TOKEN`, single-use 300 s token bound to the call and to the `contain` action) runs the same `contain_bridged` path as the senior's 9: permanent CONTAINMENT, caller re-bridged to the relay, senior dropped. Valid only while APPROVED_TRANSFER (409 otherwise). No caregiver SMS, since the caregiver acted.
- No new SMS keyword (avoids carrier opt-out words). Tests: `tests/test_fallback_b.py`, 2 dashboard tests.

## Threat note (STRIDE)
- Spoofing: the coach webhook and WebSocket must validate `X-Twilio-Signature` like every Twilio endpoint.
- Tampering: the model chooses only among approved whisper templates; code decides whether and when (invariant: model has no call control).
- Information disclosure: opaque UUID room names, no PII; no recording; transcripts redacted before Claude.
- Denial of service: `TimeLimit` and a caller-side hard cap; CPS of 1 means one coach leg per second.
- Elevation: a failed coach join must leave the call running; never silent.
