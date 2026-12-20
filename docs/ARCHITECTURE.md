# ScamShield call screening

A dedicated Twilio number answers each incoming call. The caller speaks to a screener while a caregiver sees a transcript and risk evidence in the dashboard. Only caregiver approval can connect the caller to the configured senior number. Caller ID, spoken instructions and model output have no dialing authority.

```mermaid
flowchart LR
    Caller -->|phone call| Twilio
    Twilio <-->|signed voice webhook and ConversationRelay WebSocket| API[FastAPI]
    API <-->|caller turns and structured evidence| Classifier[Anthropic classifier]
    API <-->|conversation and speech text| Speaker[Anthropic dialogue model]
    API <-->|call state, credentials and event stream| Redis
    Dashboard[Next.js caregiver dashboard] <-->|authenticated REST and SSE| API
    API <-->|alerts and signed SMS replies via Twilio| Caregiver
    API -->|approved call update| Twilio
    Twilio -->|Dial configured number| Senior
```

## From speech to a routing decision

1. Twilio posts to `/twilio/voice`. FastAPI returns TwiML for ConversationRelay and checks the signature again at the WebSocket upgrade. The configured public origin, request path and query determine the signed URL. A signed status callback is acknowledged with 204. On a terminal status (`completed`, `failed`, `busy`, `no-answer`, `canceled`) it closes the call record as `MESSAGE_CLOSED`, detaches any live relay and publishes one closing dashboard event; non-terminal statuses and unknown calls change nothing.
2. Relay setup attaches a unique connection ID to the call SID in Redis. FastAPI sends the greeting. Each nonempty final caller prompt advances the turn counter. The socket can receive an interruption during playback, cancel the reply and trim local assistant history to the prefix Twilio says was spoken.
3. The classifier evaluates caller turns together and returns a policy version, latest turn ID and categorized quotes. Code checks each quote against its cited caller turn after case and whitespace normalization. Redis rejects superseded and already assessed turns. If assessment fails, the screener asks the caller to repeat and transfer approval remains unavailable for that turn.
4. Application code sums the weights of distinct active categories and caps the result at 100. A category repeated across turns counts once. Current risk can fall as evidence changes. Peak risk only rises. The dialogue model streams text for playback and receives no call-control tools.

| Condition | Voice response and caregiver action |
| --- | --- |
| Current 0–39, peak below 70 | Continue screening. A caregiver may approve transfer after a successful assessment. |
| Current 40–69, peak below 70 | Ask a fixed clarifying question. Reserve at most one Review SMS per call. |
| Peak at least 70 | Enter containment and speak the fixed containment line. Reserve at most one Urgent SMS. Unless the containment agent is enabled, the relay ends the call after `DISCONNECT_DELAY_SECONDS` (default 45). Transfer stays blocked for this call even if current risk falls. The caregiver may enable the containment agent (at most 60 s). |

Weights are 30 for suspicious payment, 25 each for authority impersonation, family emergency and credentials/OTP, 20 each for secrecy and remote access, and 15 for urgency/threat. Quote verification checks that words occurred. The category assigned to those words is still a model judgment.

## Caregiver controls and call lifetime

Redis WATCH/MULTI transactions serialize updates to each call snapshot and transfer credential, retried at most 10 times before failing with a contention error. A reconnect supersedes earlier relay work and invalidates an outstanding approval. Approval issuance puts an eligible call into `AWAITING_APPROVAL`. Redemption checks the SID-bound digest, expiry, current assessed turn and peak risk, then consumes the credential and sets `APPROVED_TRANSFER`. If the Twilio update then fails, the call reverts to its risk-derived `SCREENING` or `REVIEW` state (the credential stays consumed) so the caregiver can retry with a new approval. While `APPROVED_TRANSFER` is set the relay skips final caller prompts (no reply, no error) so Twilio can swap in the `<Dial>`, for at most 10 seconds (`TRANSFER_GRACE_SECONDS`) before the session closes; caller speech in that window is not assessed or transcribed. New evidence or increasing risk invalidates an outstanding approval. All transfers dial `SENIOR_PHONE_NUMBER`.

The dashboard authenticates with a bearer token. Its Next.js server runs with compression off, because gzip buffers the proxied SSE stream and browsers then get no live updates. For transfer or hangup it first requests a single-use action credential for the selected call. SMS commands require a signed form from the configured caregiver number addressed to the configured Twilio number. Every alert includes a short-lived call code for `HANGUP <call-code>`. An eligible Review alert also offers `APPROVE <call-code> <token>`. The default credential lifetime is 120 seconds. END, STOP and CANCEL are never call controls. Alert reservations occur before sending, so a delivery failure that occurs before Twilio accepts the message releases the reservation and a later assessed turn can send again (a duplicate is possible after an ambiguous timeout). An Urgent SMS whose send failed is lost if the caller goes silent before another assessed turn.

The containment agent (formerly Grandma Rose, retired in ADR-022; internal names still say `rose`) is available only on an active containment relay. It speaks from a neutral prompt with no persona and asks no questions. The first activation starts a 60-second maximum window (`CONTAINMENT_MAX_SECONDS`, enforced in `set_rose`). Each activation uses the earlier of its configured deadline and the end of that original window. Disabling it before its deadline re-arms a fresh disconnect delay. Containment-agent expiry and the high-risk disconnect share one `end_call` path: it waits up to 5 seconds for pending alerts, closes the state as `MESSAGE_CLOSED` (the disconnect path skips this while Rose is active), cancels playback, sends an end frame and requests Twilio call completion. A Twilio failure is logged by error class only; the state and socket still close. Ordinary silence triggers a reprompt after 15 seconds and ends the relay after a second idle interval. Relay cleanup waits for pending alerts, then closes the owning session's state as `MESSAGE_CLOSED`, so an Urgent claim is not lost to the close race (the wait is bounded at 5 seconds; a failed SMS send releases the alert claim so a later turn can retry, NFR-003).

## ScamShield 2.0 additions

All of these feed the same deterministic scorer through `CallStateMachine.adjust` (signed, fixed deltas per code; total clamped to 0–100) and never block a call on their own.

- **Telephony signals (ADR-021, FR-016).** `/twilio/voice` forwards `StirVerstat` to the relay: `TN-Validation-Failed*` or `No-TN-Validation` adds 15, while passed or absent values add nothing. With `LOOKUP_ENABLED=1`, a Lookup v2 line-type query (3 s timeout, 1 h cache under a hashed key, successes only) adds 10 for `nonFixedVoip`. A Lookup error adds nothing.
- **Kinship handshake.** A family-emergency signal texts the caregiver `YES <code>` / `IMPOSTOR <code>` (call-bound, single use). If a safe word is set (`PUT /api/safeword`, stored as a salted hash; the LLM and logs never see it), the caller is asked to key it in (`dtmfDetection` on ConversationRelay, `#` to submit, 2 tries, 45 s). IMPOSTOR +50, failed or unanswered challenge +25, YES plus a correct safe word −40. No SMS reply means unverified, not impostor. A safe word never lowers a peak of 70+.
- **Liveness phrase (ADR-023, FR-017).** The first Review reply asks the caller to repeat three words chosen with `secrets` (no number words). A wrong or late answer (over 20 s) adds 25 before the next reply is chosen. Not asked once the state is `AWAITING_APPROVAL`.
- **Guardian Whisper (ADR-020, ADR-022; partial).** `whisper.decide` picks a fixed template under 12 words by priority (credentials, payment, remote, secrecy, urgency), with a 30 s cooldown per category, queued while the senior speaks except credentials and payment. `senior_digit` plus `CallStateMachine.escalate` handle press 9 on a bridged call: permanent containment, the caller re-bridged to the relay, an urgent SMS. The conference bridge, the coach leg that delivers the whisper, and the digit route are not built. They wait on the ADR-020 spike.
- **Rate limiting (ADR-024).** Pure ASGI middleware with a 60 s fixed window per client address and path group: `/twilio/` 300, `/api/` 120, `/ws/` 60, `/sandbox/` 10, `/demo` 30. Over the limit, HTTP gets 429 with `Retry-After` and WebSocket gets close 1008. Health probes are exempt.
- **Judge sandbox (ADR-025, FR-018; off unless `SANDBOX_ENABLED=1`).** `/demo` serves a page that solves a 16-bit SHA-256 proof of work. `POST /sandbox/call` accepts only numbers in `SANDBOX_ALLOWLIST` (a generic 403 otherwise), allows one call per number per hour and `SANDBOX_HOURLY_CAP` calls overall, and creates an outbound call with a 180 s `time_limit` to `/ws/sandbox`. That socket (signature-checked) plays a scripted scammer, speaks labelled Guardian warnings from the whisper policy, ends on 9, and texts a count-only summary.
- **Agent Connect** was evaluated and deferred (ADR-026).

## Logging and health

Logs are JSON lines (`backend/app/logging_setup.py`): `ts`, `level`, `logger`, `event` and key=value fields, redacted, with calls identified only by `call_ref` (first 8 hex of the SID's SHA-256). Exceptions are logged as `error_class` only. `GET /healthz` and `GET /readyz` are the liveness and readiness probes. uvicorn's own logs are not JSON, and its access log includes `/api/calls/{sid}` paths, so run with `--no-access-log`.

## Transcript and event boundaries

- Twilio handles audio recognition and synthesis. The application requests no recording. Keep recording disabled on the demo number.
- The relay redacts each caller turn once at ingress (then caps it at 1000 characters). The classifier, quote verification, dialogue history and dashboard all see the same masked text, so raw PII never reaches Anthropic (ADR-015). Use synthetic details for demos.
- The redactor masks email addresses and numeric patterns such as digit-form OTPs, card numbers, SSNs and phone numbers. It is a pattern filter and does not identify arbitrary names or all forms of personal information.
- Redis call snapshots store state, counters, evidence categories and cited turn IDs. They expire after `CALL_STATE_TTL_SECONDS` (default 86400, must exceed 600), refreshed on every write. One Redis client is created at app startup and shared by all requests and sockets. Caller turns are capped at 1000 characters (redacted before truncation), with at most 20 caller turns and 40 dialogue messages kept per call. Transfer secrets are stored as expiring digests. The separate dashboard stream contains redacted transcript excerpts and evidence quotes, along with the call SID. It uses approximate trimming at 2,000 events across all calls.
- SSE replays retained events after the supplied Redis stream ID. The Next.js client reconnects with its cursor and groups updates by call SID. SMS evidence uses the same redactor before truncation. The stream and alert text describe what the screener heard, not verified caller identity.

## Run a demo

Use Python 3.11+, Redis with Streams and GETDEL support, Node.js compatible with the dashboard's pinned Next.js version, and a Twilio number enabled for Voice, ConversationRelay and Messaging. Set these environment variables in the appropriate service; `.env.example` lists all of them (the app does not load it).

| Service | Variables |
| --- | --- |
| FastAPI public endpoint | `PUBLIC_BASE_URL` is the external HTTPS origin with no path. Forward HTTP and WebSocket traffic, preserving path, query and signature header. |
| Twilio | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `CAREGIVER_PHONE_NUMBER`, `SENIOR_PHONE_NUMBER`. Use E.164 format for all three numbers. |
| Anthropic | `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL`. Optional `ANTHROPIC_CLASSIFIER_MODEL` overrides the model for structured evidence extraction. |
| Redis and controls | `REDIS_URL` defaults to `redis://localhost:6379/0`. Set `DASHBOARD_TOKEN` for caregiver access. `ROSE_DURATION_SECONDS` (containment agent) defaults to 60, the hard cap. `CALL_STATE_TTL_SECONDS` defaults to 86400 (integer above 600; invalid values fail at startup). `DISCONNECT_DELAY_SECONDS` defaults to 45 (valid 5-300) and sets how long a contained call stays up before the caregiver must enable the containment agent. A shorter positive duration makes expiry observable during a demo. |
| Next.js | `BACKEND_ORIGIN` defaults to `http://127.0.0.1:8000`. Next.js forwards same-origin dashboard API requests to FastAPI. |

From the repository root on Windows, use the project interpreter and start the backend with Redis running.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints.txt   # requirements.txt is runtime only
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In another terminal, start the dashboard.

```powershell
cd dashboard
npm ci
npm run dev
npm test    # vitest; run in CI
```

1. Set the number's incoming Voice and Messaging webhooks to POST to `/twilio/voice` and `/twilio/sms` on the public origin. Configure `/twilio/status` for call status callbacks. Open the local dashboard and enter `DASHBOARD_TOKEN`.
2. Call the screening number and give a benign reason. Check that the greeting and caller transcript appear. After assessment, approve transfer in the dashboard and verify that the designated demo recipient rings.
3. Place a fresh call. For a Review example, ask for gift cards and insist on secrecy. Check the actual quoted evidence and both risk meters. Add a claim of government authority to exercise containment. The exact classifier output depends on the model. Once peak risk reaches 70, check the Urgent alert and disabled transfer control.
4. Enable the containment agent and keep the caller talking through the configured deadline. Verify that the line disconnects. To demonstrate caregiver termination separately, use a fresh alerted call and reply with the HANGUP command from its SMS before the code expires.

The pytest suite uses simulated relay events and provider substitutes. The phone calls above check external credentials, public routing, audio and carrier delivery. See the [API reference](API.md) for wire formats and response codes.
