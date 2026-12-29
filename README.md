# ScamShield 2.0

[![ci](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml/badge.svg)](https://github.com/dhonitheja/scamshield/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**ScamShield screens calls for older adults and asks a trusted caregiver before connecting a caller.** A caller may sound like a relative or know the name of the senior’s bank. ScamShield listens for what they ask the senior to do, such as reading out a verification code, buying gift cards or keeping a payment secret.

[Quick start](#quick-start) · [Call workflow](#call-workflow) · [Guardian Whisper](#guardian-whisper) · [Quantum Evidence Vault](#quantum-evidence-vault) · [Tests](#tests)

## About

Built for the Twilio Voice AI Hackathon (Track 1), ScamShield combines Twilio ConversationRelay, Claude, FastAPI, Redis and a Next.js caregiver dashboard. Claude speaks with callers and identifies suspicious requests. Application code checks the evidence, calculates risk and controls calls.

**Project status** — This repository includes screening, caregiver controls, direct transfer, experimental [Guardian Whisper coaching](docs/design/adrs/ADR-027-whisper-bridge.md) and the [Quantum Evidence Vault lab](docs/QUANTUM-VAULT.md). Use direct transfer with `WHISPER_BRIDGE=0` for the baseline demo. Keep live evidence capture disabled.

Screening can miss fraud. Verify unexpected requests by calling the person or organization through a number you already trust.

## Call workflow

```mermaid
sequenceDiagram
    participant C as Caller
    participant A as Screening agent
    participant P as Risk engine
    participant G as Caregiver
    participant S as Senior
    C->>A: Explain the reason for calling
    A->>P: Redacted speech and cited evidence
    P->>P: Verify quotes and update peak risk
    alt Peak risk reaches 70
        P->>G: Urgent alert
        P->>A: Contain caller and block transfer
    else Below containment threshold
        P->>G: Request a decision
        G->>P: Submit single-use approval
        P->>P: Recheck call state and latest turn
        alt Approval still valid
            P->>S: Connect the approved call
            G->>P: Optionally contain or hang up
        else Approval stale or missing
            P->>A: Keep the senior disconnected
        end
    end
```

1. **Screen.** The agent identifies itself as an automated assistant, asks who is calling and why, and redacts recognizable sensitive patterns before model processing.
2. **Extract, then verify.** A second Claude call tags scam signals with the caller's exact words. Code drops any quote that doesn't appear verbatim in what the caller said.
3. **Score in code.** Fixed weights add up to a risk score. Telephony signals feed in too: failed STIR/SHAKEN attestation +15, non-fixed VoIP +10, and a stated name ("my name is…") that doesn't match Twilio Lookup Caller Name +10. None of them blocks a call on its own.
   - **Screening (0–39):** normal conversation.
   - **Review (40–69):** fixed clarifying line, a 3-word liveness phrase to repeat, and one caregiver SMS.
   - **Containment (peak ≥70):** permanent. The caller hears a neutral line, the caregiver gets an urgent SMS, and the call auto-ends after `DISCONNECT_DELAY_SECONDS` (default 45 s). The caregiver can instead start a neutral containment agent, capped at 60 s in code.
4. **Kinship check.** A caller claiming to be family triggers an SMS to the caregiver (`YES <code>` / `IMPOSTOR <code>`) and, if a safe word is set, a keypad challenge. IMPOSTOR +50, failed challenge +25, YES plus a correct safe word −40. A familiar voice alone cannot authorize a transfer.
5. **Caregiver decides.** They watch a live, redacted transcript on the dashboard or reply by SMS. A transfer needs a fresh single-use token bound to that call.
6. **Intervene after transfer.** The dashboard’s **Contain** action asks Twilio to disconnect the senior and return the caller to containment. If the redirect is unconfirmed, use **Hang up** and check on the senior directly. The optional `SENIOR_TRANSFER_SMS=1` sends a fixed safety text during direct transfer.

## Architecture

```mermaid
flowchart TD
    Caller((Caller)) --> Voice[Twilio Programmable Voice]
    Voice <-->|ConversationRelay| API[FastAPI voice service]
    API <-->|Redacted turns and evidence| AI[Claude]
    API --> Risk[Quote checks and fixed risk weights]
    Lookup[Attestation and optional Lookup] --> Risk
    Risk <--> State[(Redis call state)]
    State <--> API
    Family[Caregiver] <--> Dashboard[Next.js dashboard]
    Dashboard <-->|Authenticated actions and events| API
    Family <-->|SMS commands and alerts| Voice
    Voice <-->|Signed webhooks and call updates| API
    Voice -->|Approved transfer| Senior((Senior))
    API -.->|Experimental conference| Coach[Guardian Whisper]
    Coach -.->|Intended private warning| Senior
```

### How it uses Twilio

| Twilio product | What ScamShield does with it |
|---|---|
| **ConversationRelay** | Every inbound call is answered by the Claude screener over the ConversationRelay WebSocket (speech-to-text, text-to-speech, interruptions, keypad digits). The containment agent and the Guardian coach leg also run on it. |
| **Programmable Voice** (TwiML, REST call updates, status callbacks) | Transfers to the senior with `<Dial>` only after caregiver approval, pulls the caller back into containment, ends calls on `HANGUP`, and reconciles hang-ups from status callbacks. |
| **Conference** (coaching participant) | The optional coach targets the senior participant. Audio isolation still needs a two-device test. |
| **Programmable Messaging** | Review and Urgent alerts to the caregiver; `HANGUP`, `APPROVE`, `YES` and `IMPOSTOR` replies; an optional safety text to the senior. |
| **Lookup v2** | Line type (non-fixed VoIP +10) and Caller Name (stated name mismatch +10), opt-in. |
| **STIR/SHAKEN** (`StirVerstat`) | Failed or missing caller attestation adds +15. |

## Guardian Whisper

The screening agent talks to the caller **before transfer**. Guardian Whisper listens **after transfer** and can send a short, fixed warning. Caller speech never becomes the warning text. The coach cannot approve a transfer.

| Live test | Result and engineering response |
|---|---|
| SIP destination | Both phone legs joined. Twilio returned [32009](https://www.twilio.com/docs/api/errors/32009) for the unregistered SIP endpoint. The SIP webhook never received `X-Room`. Keep SIP authentication enabled. |
| Direct conference participant | The development build connected a [TwiML app directly to the conference](https://www.twilio.com/en-us/changelog/added-support-of-adding-a-twiml-app-directly-to-a-conference). The signed webhook received the room ID and ConversationRelay delivered speech. |
| Model configuration | A placeholder model ID caused a lookup error. Selecting an available Claude model restored classification. |
| Two-device media trial | Only the senior reported hearing the warning. Pressing 9 disconnected the senior and triggered containment. Twilio rejected the caller redirect. The revised completion callback has passed offline tests only. |

The supervised tests used a preapproved room and skipped inbound screening and caregiver approval delivery. **Do not rely on keypad 9 during live conferences.** The development app now advises hanging up. Hanging up alone does not establish permanent containment.

For the next test, use two consenting participants on independent devices. Keep calls separate, wear headphones and use a fictional request. Check who hears the warning, whether 9 reaches the server and whether the senior disconnects. Check the dashboard state separately. Never use a real code.

## Quantum Evidence Vault

The optional development lab lets a reviewer check whether an incident changed after signing. It uses synthetic calls, isolated credentials and a separate database. Live capture is off by default.

```mermaid
flowchart LR
    Events[Selected events] --> Queue[(Redis queue)]
    Queue --> Worker[Signing worker]
    Worker -->|Signed manifest and events| DB[(PostgreSQL)]
    DB --> Reader[Vault reader]
    Trust[Trusted public keys] --> Reader
    Reader -->|All checks pass| Export[Signed JSON export]
    Reader -->|Any check fails| Block[Block export]
```

1. The recorder selects risk changes, allowed excerpts and intervention outcomes. It excludes raw audio and unrestricted transcripts. Signing runs after the call closes.
2. Each event links to the previous event’s SHA-256 digest. The worker signs a manifest containing the incident identity, event count and final digest with **Ed25519** and **ML-DSA-65**. The latter supplies a post-quantum signature on conventional hardware.
3. The reviewer checks both signatures and recomputes the event chain. In the tampering demo, editing an event leaves the signed manifest intact but breaks the chain, so export fails. Restoring the original restores verification.

A verified record establishes integrity against trusted keys. It cannot prove that fraud occurred, that a warning was heard or that every event was captured. Production use still needs durable recovery, independent checkpoints and protected signing keys.

## Safety and privacy

- Twilio requests require signature validation. Caregiver dashboard actions require authentication. Approval tokens are short-lived, single-use and bound to a call.
- Redaction reduces exposure of numbers and email addresses. It can miss sensitive data. Use synthetic details for demos and keep access logs off.
- Optional caller-name checks use a one-hour cache of unsalted hashes. Someone with a candidate list could guess names. Leave `LOOKUP_ENABLED` off unless you accept that trade-off.
- Keep tokens, phone numbers, signing keys, exports and tunnel credentials out of Git. Never post a dashboard token or test phone number in a public issue.

## Quick start

From the repository root, create `.env` only if it does not already exist. Configure the values below before starting Docker Compose.

```sh
test -f .env || cp .env.example .env
# Edit .env before continuing.
docker compose up --build # Redis + backend on 127.0.0.1:8000 + dashboard on 127.0.0.1:3000
```

- `GET http://127.0.0.1:8000/readyz` returns `{"status":"ready"}` once Redis is reachable.
- Sign in to the dashboard at http://localhost:3000 with your `DASHBOARD_TOKEN`.

In PowerShell, create the configuration with `if (!(Test-Path .env)) { Copy-Item .env.example .env }` before editing it.

To run the services locally with Redis in Docker, use Python 3.11+ and Node 22.12+. In PowerShell, start the backend in one terminal.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt
docker compose up -d redis
.venv\Scripts\python -m uvicorn backend.app.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log
```

In a second terminal at the repository root, start the dashboard.

```powershell
cd dashboard
npm ci
npm run dev
```

Keep `--no-access-log`: uvicorn access logs are plain text and would record call SIDs.

## Connect Twilio and Claude

1. Run the backend on a host with a persistent HTTPS origin and put it in `PUBLIC_BASE_URL` (no path). Twilio signatures are checked against this exact origin. See [`docs/DEPLOY.md`](docs/DEPLOY.md).
2. On your Twilio number, set three webhooks:
   - **Call comes in:** `POST {PUBLIC_BASE_URL}/twilio/voice`
   - **Status changes:** `POST {PUBLIC_BASE_URL}/twilio/status`
   - **Message comes in:** `POST {PUBLIC_BASE_URL}/twilio/sms`
3. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `SENIOR_PHONE_NUMBER`, `CAREGIVER_PHONE_NUMBER` and a strong `DASHBOARD_TOKEN`. Use E.164 phone numbers and consenting recipients.
4. Set `ANTHROPIC_API_KEY` and choose an available `ANTHROPIC_MODEL` that supports structured outputs. Check [the environment template](.env.example) for optional settings.
5. For the development coach, configure a TwiML app to POST to `{PUBLIC_BASE_URL}/twilio/whisper`. Set `COACH_APP_SID` and `WHISPER_BRIDGE=1` only in a supervised environment. The app takes precedence over SIP.
6. Review provider pricing, set a test budget and limit call durations. Billing may lag. [Deployment notes](docs/DEPLOY.md) cover hosting and cost controls.

## Three scenarios to try

The optional judge sandbox simulates warnings on a single call. It cannot demonstrate conference privacy. Enable `SANDBOX_ENABLED` and configure `SANDBOX_ALLOWLIST` before using it. The sandbox calls your phone (allowlisted numbers only, one call per number per hour, 3 minute cap). You play the senior while a scripted scammer works on you. Between lines, ScamShield speaks short warnings labelled "Guardian, for you only". Press 9 to leave. A summary SMS afterwards gives the scenario, how many warnings you heard, and whether you pressed 9.

| Scenario | The scammer says | Guardian warnings you hear |
|---|---|---|
| **Bank fraud desk** | "This is the fraud department at your bank…", then urgency, a code request, secrecy and a wire transfer | Pressure means scam; never read out codes; real officials never demand secrecy; gift cards, wires and crypto are scams |
| **Tech-support remote access** | "Your computer is sending us virus alerts…", then "download AnyDesk" and gift-card fees | Banks never ask you to install apps; pressure means scam; gift cards are scams |
| **Grandson in trouble** | "Grandma? It's me. I'm in trouble…", then secrecy, bail in gift cards and hurry | Real officials never demand secrecy; gift cards are scams; pressure means scam. On the real number, a family claim also starts the kinship check below |

On the real screening number, the same pressure moves the call to **Review** (clarifying questions, a liveness phrase, one caregiver SMS) or **Containment** (fixed neutral line, urgent SMS, the call auto-ends after about 45 s unless the caregiver starts the 60 s containment agent).

## Tests

The local regression suite passed **483 Python tests** and **17 dashboard tests**. The [offline media tests](docs/DEPLOY.md#offline-media-test) exercise worker failures, concurrent audio, late warnings and caller containment with disposable Redis. The [managed-state drill](docs/DEPLOY.md#multiple-hosts) checks TLS and recovery across two replicas on one host. The [load test results](docs/DEPLOY.md#interpreting-the-load-test) include timing and simulator limitations for 60 simultaneous calls. The CI badge tracks the published code.

The [production deployment guide](docs/DEPLOY.md) covers the transfer pause, AI outage response, caregiver gateway, estimated transfer budget and multilingual settings. Follow the [release and recovery runbook](docs/PRODUCTION-RECOVERY.md) before a pilot. A successful local drill does not certify live carrier behavior or regional failover.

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
  twilio_webhooks.py  voice, status and SMS webhooks; Lookup; transfers; press-9 / Contain path
  whisper.py          Guardian Whisper policy (templates, priority, cooldown)
  whisper_bridge.py   Conference bridge and coach leg (off unless WHISPER_BRIDGE=1)
  coach_spike.py      ADR-020 live-test routes (off unless COACH_SPIKE=1)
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
- [`docs/design/adrs/`](docs/design/adrs/): architecture decision records (ADR-001 to ADR-027).
- [`docs/requirements/`](docs/requirements/): requirements, user stories, traceability.
- [`CHANGELOG.md`](CHANGELOG.md): release notes and known gaps.

## Development milestones

The project began on December 10, 2026.

- **Dec 10–11:** ConversationRelay screener with streamed replies, Twilio signature checks on webhooks and the WebSocket, quote-verified Claude classifier, Redis state machine with single-use approval tokens, caregiver SMS commands, Next.js live dashboard.
- **Dec 12–13:** high-risk auto-disconnect, status-callback reconciliation, bounded Twilio REST failures with transfer revert, JSON logs without PII, health probes, CI (Ruff, mypy, coverage gate, Python 3.11 + 3.13), Docker image, v0.2.0.
- **Dec 18:** ScamShield 2.0 begins. Redaction gaps closed (spoken digits, "double five", separators), dashboard lint/typecheck, bandit and gitleaks in CI, **kinship handshake** (YES/IMPOSTOR SMS and keypad safe word), **STIR/SHAKEN and Lookup line-type signals**.
- **Dec 19:**
  - Lookup bounded and cached.
  - **Grandma Rose retired** for a neutral containment agent with a 60 s hard cap.
  - **Guardian Whisper policy** and the **press-9 state transition**.
  - **Liveness phrase**, and a dashboard safe-word form.
  - **Rate limiting** on every public endpoint.
  - **Judge sandbox**.
  - A bridged-call teardown bug fixed, and keypad detection enabled on live calls.
  - Fixes from an independent review (proxy-aware rate limiting, late kinship replies, safe-word try counting).
  - **Guardian Whisper conference bridge** behind `WHISPER_BRIDGE=1`: the caller waits in a room with a random ID, the senior is dialled, the coach attempts to join, and the handler accepts forwarded keypad events (ADR-027).
- **Dec 20:**
  - **Caller-name mismatch signal** (Lookup Caller Name, phrase-matched in code, FR-016.4).
  - SIP authentication for the coach leg.
  - **Fallback B**: optional senior safety text on transfer, and a dashboard **Contain** button (ADR-020).
- **Dec 21:** Tested direct TwiML app coaching on real calls. Verified synthetic vault tampering and recovery separately.

## Next steps

- Verify the caller hears the containment response after 9 and confirm senior disconnection before test cleanup. Run the [offline cross-worker test](docs/DEPLOY.md#offline-media-test) before supervised trials.
- Repeat the 64-event verification benchmark on Linux. The earlier run exceeded the 10 ms p95 target. A subsequent Windows run passed.
- Review tenant isolation, retention, backup restoration and key custody before storing real incidents.

ScamShield is a hackathon prototype and has not completed a production security review. Licensed under [MIT](LICENSE).
