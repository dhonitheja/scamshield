# ScamShield

[![ci](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml/badge.svg)](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**An AI call screener that stands between a senior and phone scammers. Claude talks, and deterministic code decides.**

ScamShield answers every call to a senior's Twilio number. It screens the caller with Claude, scores scam evidence in code, and checks that callers claiming to be family really are. The call only rings through after a family caregiver approves it.

- **Try it:** judge sandbox at `https://<your-host>/demo` <!-- fill in after deploy -->
- **Call it:** dial-in number `+1 XXX XXX XXXX` <!-- fill in after deploy -->

Built for the Twilio Voice AI Hackathon (Track 1) on Twilio ConversationRelay, Anthropic Claude, FastAPI, Redis and Next.js.

## Three scenarios to try

The judge sandbox calls your phone (allowlisted numbers only, one call per number per hour, 3 minute cap). You play the senior while a scripted scammer works on you. Between lines, ScamShield speaks short warnings labelled "Guardian, for you only". Press 9 to leave. A summary SMS afterwards gives the scenario, how many warnings you heard, and whether you pressed 9.

| Scenario | The scammer says | Guardian warnings you hear |
|---|---|---|
| **Bank fraud desk** | "This is the fraud department at your bank…", then urgency, a code request, secrecy and a wire transfer | Pressure means scam; never read out codes; real officials never demand secrecy; gift cards, wires and crypto are scams |
| **Tech-support remote access** | "Your computer is sending us virus alerts…", then "download AnyDesk" and gift-card fees | Banks never ask you to install apps; pressure means scam; gift cards are scams |
| **Grandson in trouble** | "Grandma? It's me. I'm in trouble…", then secrecy, bail in gift cards and hurry | Real officials never demand secrecy; gift cards are scams; pressure means scam. On the real number, a family claim also starts the kinship check below |

On the real screening number, the same pressure moves the call to **Review** (clarifying questions, a liveness phrase, one caregiver SMS) or **Containment** (fixed neutral line, urgent SMS, the call auto-ends after about 45 s unless the caregiver starts the 60 s containment agent).

## How it works

```mermaid
flowchart LR
    Caller((Caller)) -->|calls| Twilio[Twilio number]
    Twilio -->|STIR/SHAKEN + Lookup line type| Signals[Telephony signals]
    Twilio <-->|ConversationRelay WebSocket| Relay[ScamShield relay]
    Relay -->|redacted turns| Claude[Claude screener]
    Relay -->|redacted turns| Classifier[Claude evidence extractor]
    Classifier -->|quotes verified in code| Scorer[Fixed-weight scorer]
    Signals --> Scorer
    Scorer <--> Redis[(Redis state machine)]
    Redis --> Dashboard[Caregiver dashboard]
    Redis -->|Review / Urgent / YES-IMPOSTOR SMS| Caregiver((Caregiver))
    Caregiver -->|HANGUP / APPROVE / YES / IMPOSTOR| Twilio
    Dashboard -->|single-use approval| Redis
    Redis -->|approved transfer only| Senior((Senior))
```

1. **Screen.** A Claude screener greets the caller, says it is an automated assistant, and asks who they are and why they're calling. Caller speech is redacted on arrival, so card numbers, codes and phone numbers never reach Claude.
2. **Extract, then verify.** A second Claude call tags scam signals with the caller's exact words. Code drops any quote that doesn't appear verbatim in what the caller said.
3. **Score in code.** Fixed weights add up to a risk score. Telephony signals feed in too: failed STIR/SHAKEN attestation +15, non-fixed VoIP +10.
   - **Screening (0–39):** normal conversation.
   - **Review (40–69):** fixed clarifying line, a 3-word liveness phrase to repeat, and one caregiver SMS.
   - **Containment (peak ≥70):** permanent. The caller hears a neutral line, the caregiver gets an urgent SMS, and the call auto-ends after `DISCONNECT_DELAY_SECONDS` (default 45 s). The caregiver can instead start a neutral containment agent, capped at 60 s in code.
4. **Kinship check.** A caller claiming to be family triggers an SMS to the caregiver (`YES <code>` / `IMPOSTOR <code>`) and, if a safe word is set, a keypad challenge. IMPOSTOR +50, failed challenge +25, YES plus a correct safe word −40. A cloned voice alone isn't enough.
5. **Caregiver decides.** They watch a live, redacted transcript on the dashboard or reply by SMS. A transfer needs a fresh single-use token bound to that call.

## Safety rules (enforced in code, covered by tests)

- **The AI has no call control.** Claude can't transfer, hang up, dial or choose a destination. Only the Redis state machine can.
- **Every transfer needs caregiver approval:** a single-use token that expires within 5 minutes, is bound to the call and is stored only as a hash. Caller ID and allowlists grant nothing.
- **No recording.** PII is masked before it reaches Claude, logs, SMS or the dashboard. That covers digits, spoken digits ("four one one one", "double five"), cards, OTPs, phones and emails.
- **SMS commands avoid carrier opt-out words.** Hangup is `HANGUP <code>`, never STOP, END or CANCEL. Every command is call-bound and replay-protected.
- **Every Twilio webhook and WebSocket checks `X-Twilio-Signature`.** Every public endpoint is rate-limited, and every call has a maximum duration.
- **It fails safe.** If Claude, Lookup or Twilio REST fails, the call continues on fixed lines and never goes silent.

## Major updates built during the hackathon (after Dec 1, 2026)

All of ScamShield was built during the hackathon window. The repo starts on Dec 10, 2026.

- **Dec 10–11:** ConversationRelay screener with streamed replies, Twilio signature checks on webhooks and the WebSocket, quote-verified Claude classifier, Redis state machine with single-use approval tokens, caregiver SMS commands, Next.js live dashboard.
- **Dec 12–13:** high-risk auto-disconnect, status-callback reconciliation, bounded Twilio REST failures with transfer revert, JSON logs without PII, health probes, CI (Ruff, mypy, coverage gate, Python 3.11 + 3.13), Docker image, v0.2.0.
- **Dec 18:** ScamShield 2.0 begins. Redaction gaps closed (spoken digits, "double five", separators), dashboard lint/typecheck, bandit and gitleaks in CI, **kinship handshake** (YES/IMPOSTOR SMS and keypad safe word), **STIR/SHAKEN and Lookup line-type signals**.
- **Dec 19:**
  - Lookup bounded and cached.
  - **Grandma Rose retired** for a neutral containment agent with a 60 s hard cap.
  - **Guardian Whisper policy** and the **press-9 state transition** (not yet wired to a live digit source; waits on the bridge).
  - **Liveness phrase**, and a dashboard safe-word form.
  - **Rate limiting** on every public endpoint.
  - **Judge sandbox**.
  - A bridged-call teardown bug fixed, and keypad detection enabled on live calls.

Not built yet: the Guardian Whisper conference bridge and coach-leg audio delivery (waiting on the ADR-020 spike), and the caller-name mismatch signal. Twilio Agent Connect migration was deferred (ADR-026).

## Quick start

You need Docker. Fill in `.env`, then run one command:

```sh
cp .env.example .env      # Windows: Copy-Item .env.example .env — then fill in real values (.env is gitignored)
docker compose up --build # Redis + backend on 127.0.0.1:8000 + dashboard on 127.0.0.1:3000
```

- `GET http://127.0.0.1:8000/readyz` returns `{"status":"ready"}` once Redis is reachable.
- Sign in to the dashboard at http://localhost:3000 with your `DASHBOARD_TOKEN`.

To work without Docker, use Python 3.11+ and Node 22.12+:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt
docker compose up -d redis
.venv\Scripts\python -m uvicorn backend.app.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log
cd dashboard; npm ci; npm run dev
```

Keep `--no-access-log`: uvicorn access logs are plain text and would record call SIDs.

## Connect Twilio and Claude

1. Run the backend on a host with a persistent HTTPS origin and put it in `PUBLIC_BASE_URL` (no path). Twilio signatures are checked against this exact origin. See [`docs/DEPLOY.md`](docs/DEPLOY.md).
2. On your Twilio number, set three webhooks:
   - **Call comes in:** `POST {PUBLIC_BASE_URL}/twilio/voice`
   - **Status changes:** `POST {PUBLIC_BASE_URL}/twilio/status`
   - **Message comes in:** `POST {PUBLIC_BASE_URL}/twilio/sms`
3. Fill in the rest of `.env`. [`.env.example`](.env.example) documents every variable, including the off-by-default flags `LOOKUP_ENABLED`, `SANDBOX_ENABLED` and `SANDBOX_ALLOWLIST`.
4. **Set spend caps in Twilio and Anthropic before going live** (see [`docs/DEPLOY.md`](docs/DEPLOY.md)).

## Tests

```powershell
.venv\Scripts\python -m pytest -q --cov    # backend: fakeredis + mocks, no network; coverage gate 80%
.venv\Scripts\ruff check .; .venv\Scripts\ruff format --check .; .venv\Scripts\mypy
cd dashboard; npm test; npm run lint; npm run typecheck
```

The suite includes adversarial cases: prompt injection through the real SDK path, forged webhooks, replayed and expired SMS codes, PII in many formats, rate-limit floods and sandbox abuse. CI runs all of it on Python 3.11 and 3.13, plus bandit, gitleaks and the dashboard build.

## Project layout

```text
backend/app/
  main.py             FastAPI app, health probes, JSON logging, rate limit
  ws_relay.py         per-call ConversationRelay loop, kinship, liveness, auto-disconnect
  classifier.py       Claude evidence extraction and quote verification
  state_machine.py    Redis WATCH/MULTI call state, approval tokens, alert limits
  twilio_webhooks.py  voice, status and SMS webhooks; Lookup; transfers; press-9 transition (no route yet)
  whisper.py          Guardian Whisper policy (templates, priority, cooldown)
  sandbox.py          judge demo: proof of work, allowlist, scripted scammer
  dashboard_api.py    authenticated SSE stream, caregiver controls, safe word
  security.py         Twilio signature checks and PII redaction
  rate_limit.py       per-client fixed-window limiter
dashboard/            Next.js caregiver dashboard and its tests
tests/                backend test suite
docs/                 architecture, deployment, requirements, ADRs, API reference
```

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): components, call flow and the 2.0 additions.
- [`docs/DEPLOY.md`](docs/DEPLOY.md): persistent TLS hosting and spend caps.
- [`docs/RELEASE-CHECKLIST.md`](docs/RELEASE-CHECKLIST.md): pre-submission checklist.
- [`docs/API.md`](docs/API.md): HTTP, WebSocket, SMS and dashboard API.
- [`docs/design/adrs/`](docs/design/adrs/): architecture decision records (ADR-001 to ADR-026).
- [`docs/requirements/`](docs/requirements/): requirements, user stories, traceability.
- [`CHANGELOG.md`](CHANGELOG.md): release notes and known gaps.

## Status

Hackathon project. It has not had a production security review. Known gaps are listed in [`CHANGELOG.md`](CHANGELOG.md). Licensed under [MIT](LICENSE).
