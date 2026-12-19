# ScamShield

[![ci](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml/badge.svg)](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml)

ScamShield is an AI call screener that protects a senior from phone scams. It answers every inbound call on a Twilio number, talks to the caller, and only lets the call through when a family caregiver approves it. Scam calls never reach the senior.

It is built on Twilio ConversationRelay, Anthropic Claude, FastAPI, Redis and a Next.js caregiver dashboard.

## How it works

```mermaid
flowchart LR
    Caller((Caller)) -->|calls| Twilio[Twilio number]
    Twilio -->|ConversationRelay WebSocket| Relay[ScamShield relay]
    Relay -->|screener reply| Claude[Claude]
    Relay -->|evidence extraction| Classifier[Claude classifier]
    Relay <--> Redis[(Redis state machine)]
    Redis --> Dashboard[Caregiver dashboard]
    Redis -->|Review / Urgent SMS| Caregiver((Caregiver))
    Caregiver -->|APPROVE or HANGUP| Twilio
    Dashboard -->|approve, hang up, Rose| Redis
    Relay -->|approved transfer| Senior((Senior))
```

1. **Screen.** A Claude screener greets the caller and asks who they are and why they're calling.
2. **Extract evidence.** A second Claude call pulls out scam signals (payment pressure, credential requests, urgency, impersonation) together with the caller's exact words. Code checks that each quote really appears in what the caller said and drops any that don't.
3. **Score in code.** Risk scores and bands come from fixed weights in code, not from the model:
   - **Screening** (0 to 39): normal conversation.
   - **Review** (40 to 69): the screener asks clarifying questions, and the caregiver gets one SMS.
   - **Containment** (70 to 100): the call can never be transferred. The caregiver gets an urgent SMS, and the call ends after about 45 s unless the caregiver starts Grandma Rose mode.
4. **Caregiver decides.** The caregiver watches a live redacted transcript on the dashboard, or replies by SMS. A transfer needs a fresh single-use approval token tied to that call.

## Safety rules

These are enforced in code and covered by tests:

- **The AI has no call control.** Claude can't transfer, hang up or choose a destination. Only the deterministic state machine can.
- **Every transfer needs caregiver approval.** The token is single-use, expires within 5 minutes, is bound to the call, and is stored only as a hash. Caller ID and allowlists grant nothing.
- **Recording is off.** Card numbers, PINs, one-time codes, phone numbers and emails are masked before they reach Claude, logs, SMS or the dashboard.
- **The SMS hangup keyword is `HANGUP <code>`.** It never uses `STOP`, `END` or `CANCEL`, which carriers treat as opt-out words.
- **Grandma Rose mode is time-boxed.** This optional persona keeps a scammer busy instead of the senior. It runs 2 minutes by default and is capped at 10 minutes in code.

## Quick start

You need Python 3.11+, Node 22.12+ and Docker.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt   # pinned versions
cd dashboard; npm ci; cd ..
Copy-Item .env.example .env        # fill in real values; .env is gitignored
docker compose up -d redis         # Redis 7.4 on 127.0.0.1:6379
```

On macOS or Linux, use `.venv/bin/python` and `cp .env.example .env`.

Run the backend and the dashboard in separate terminals:

```powershell
.venv\Scripts\python -m uvicorn backend.app.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log
cd dashboard; npm run dev          # http://localhost:3000, proxies /api to the backend
```

- `GET http://127.0.0.1:8000/readyz` returns `{"status":"ready"}` once Redis is reachable.
- Sign in to the dashboard with your `DASHBOARD_TOKEN`.
- Keep `--no-access-log`: uvicorn access logs are plain text and would record call SIDs.

## Connect Twilio and Claude

1. Expose the backend over HTTPS with `ngrok http 8000`. Put the `https://…` origin (no path) in `PUBLIC_BASE_URL`, then restart uvicorn. Twilio request signatures are checked against this exact origin.
2. In the Twilio console, on your number:
   - **A call comes in:** `POST {PUBLIC_BASE_URL}/twilio/voice`
   - **Call status changes:** `POST {PUBLIC_BASE_URL}/twilio/status`
   - **A message comes in:** `POST {PUBLIC_BASE_URL}/twilio/sms`
3. Set the remaining values in `.env`. [`.env.example`](.env.example) documents every one.
   - `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_PHONE_NUMBER`.
   - `CAREGIVER_PHONE_NUMBER`, the only phone allowed to send SMS commands.
   - `SENIOR_PHONE_NUMBER`, the transfer target.
   - `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` and `DASHBOARD_TOKEN`.
   - On a Twilio trial account, the caregiver and senior numbers must be verified caller IDs.

## Live test checklist

Call your Twilio number from a phone that isn't the caregiver's, with the dashboard open:

| Scenario | Say or do | Expected |
|---|---|---|
| Legitimate caller | "Hi, it's Dr. Lee's office confirming Tuesday's appointment." | Risk stays low; **Approve transfer** rings the senior |
| Review band | "This is your bank, we need to verify a recent payment." | Clarifying reply; one Review SMS with `HANGUP` and `APPROVE` commands |
| Scam caller | "Grandma, I'm in jail, I need gift cards now, read me the code on the back." | Containment line; one Urgent SMS; call ends after about 45 s unless Rose mode is started |
| SMS hangup | Reply `HANGUP <code>` from the caregiver phone | The call ends and the dashboard shows it closed |
| SMS transfer | Reply `APPROVE <code> <token>` during a review-band call | The call is put through to the senior |
| Transfer failure | Restart with a wrong `TWILIO_ACCOUNT_SID`, then approve from the dashboard | Dashboard reports the failure; screening continues and the caller can keep talking |

## Tests

```powershell
.venv\Scripts\python -m pytest -q --cov    # 213 backend tests, coverage gate 80% (about 97%)
cd dashboard; npm test                     # caregiver-action integration tests (Vitest)
.venv\Scripts\ruff check .; .venv\Scripts\ruff format --check .; .venv\Scripts\mypy
```

- The backend tests use fakeredis and mocks, so they need no network, Twilio account or API key.
- They include adversarial cases: prompt injection through the real SDK path, forged webhooks, replayed and expired SMS codes, and PII in nine formats.
- CI runs everything on Python 3.11 and 3.13, plus the dashboard tests and production build.

## Project layout

```text
backend/app/
  main.py             FastAPI app, /healthz, /readyz, JSON logging
  ws_relay.py         per-call ConversationRelay loop, screened replies, auto-disconnect
  classifier.py       Claude evidence extraction and quote verification
  state_machine.py    Redis WATCH/MULTI call state, approval tokens, alert limits
  twilio_webhooks.py  voice, status and SMS webhooks; SMS alerts; transfers
  dashboard_api.py    authenticated SSE stream and caregiver controls
  security.py         Twilio signature checks and PII redaction
dashboard/            Next.js caregiver dashboard and its tests
tests/                backend test suite
docs/                 requirements, architecture, ADRs and API reference
```

## Documentation

- [`docs/API.md`](docs/API.md): HTTP, WebSocket, SMS and dashboard API.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): components and call flow.
- [`docs/design/adrs/`](docs/design/adrs/): architecture decision records.
- [`docs/requirements/`](docs/requirements/): requirements, user stories and the traceability matrix.
- [`IDEA.md`](IDEA.md): the project spec, revised Dec 18, 2026 for ScamShield 2.0.
- [`CHANGELOG.md`](CHANGELOG.md): release notes, including known gaps.

## Roadmap: ScamShield 2.0 (planned, not built yet)

Phones now screen calls before they ring. 2.0 protects the call after it connects. Details and weights are in [`IDEA.md`](IDEA.md).

- **Built:** kinship handshake (SMS check plus keypad safe word, `PUT /api/safeword`), STIR/SHAKEN and Lookup risk signals, neutral containment line.
- **Not built yet:** Guardian Whisper, judge sandbox, liveness phrase, caller-name mismatch signal, Rose removal.
- **Guardian Whisper:** approved calls bridge into a Twilio Conference and ScamShield coaches the senior in their ear when the caller pivots to a scam. The senior presses 9 to leave and the caller goes to a containment agent.
- **Kinship handshake:** a caller claiming to be family triggers an SMS check to the real relative plus a keypad safe word, so a cloned voice isn't enough.
- **Telephony signals:** STIR/SHAKEN attestation and Lookup line type feed the existing scorer.
- **Judge sandbox:** a judge enters their number and plays the senior against a scripted AI scammer.
- **Grandma Rose is being demoted (containment line done; Rose code still present)** to a plain 60-second containment agent (no persona, no baiting).

## Status

Version 0.2.0. This project was built for the Twilio Voice AI Hackathon and has not been through a production security review. Known gaps are listed in [`CHANGELOG.md`](CHANGELOG.md). They include slash-separated digits and "double five"-style number words getting past redaction, and no lint for the dashboard.
