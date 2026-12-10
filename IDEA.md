# ScamShield v2.0 — Project Specification (Twilio Voice AI Hackathon Track 1)

## 1. Overview & Goal

ScamShield v2.0 is a real-time inbound voice screening and scam-containment agent built for the **Twilio Voice AI Hackathon (Track 1)**. It answers inbound calls on a dedicated Twilio phone number using **Twilio ConversationRelay** before any call can reach a senior living alone.

### Core Objectives
- **Pre-Connection Caller Screening:** Every inbound call is answered by the ScamShield voice agent, which converses naturally with the caller to determine identity, relationship, and purpose before any transfer to the senior is permitted.
- **Quote-Verified Evidence Extraction:** A parallel structured classifier evaluates each caller utterance, extracts scam/social-engineering signals, and pairs each signal with a verbatim quote verified against the cited transcript turn.
- **Deterministic Routing Authority:** All call control—transfers, hangups, destination selection, and containment transitions—is enforced strictly by deterministic application code and a Redis-backed state machine. Conversational LLMs have zero authority to transfer, terminate, or alter call destinations.
- **Family SMS Alerting & Out-of-Band Approval:** Family caregivers receive real-time, rate-limited SMS alerts (`Review` or `Urgent`) with quote-verified evidence and single-use, short-lived approval/action tokens bound to the active `callSid`.
- **Authenticated Live Dashboard:** Caregivers monitor active calls, live redacted transcripts, risk progression (`current_risk` vs. `peak_risk`), extracted evidence, and call controls over an authenticated Next.js dashboard powered by Server-Sent Events (SSE).
- **Optional Time-Bounded "Grandma Rose" Containment:** For high-risk scam calls (70–100), the senior is never connected (or is protected from connection), and the system can optionally transition the caller into a time-bounded **Grandma Rose** AI persona (default 2 minutes, hard maximum 10 minutes) to safely waste the scammer's time and gather intelligence without risking the senior.

---

## 2. Tech Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Runtime & Language** | Python 3.11+ | Backend application, async WebSocket handling, and state machine |
| **Web & API Framework** | FastAPI | HTTP webhooks, SSE streaming endpoints, REST controls, WebSocket server |
| **Real-Time Voice Transport** | WebSockets + Twilio ConversationRelay | Low-latency bidirectional STT/TTS voice streaming and DTMF/interrupt events |
| **Messaging** | Twilio Programmable Messaging (SMS) | Caregiver `Review` / `Urgent` alerts and inbound `HANGUP <call-code>` / approval commands |
| **Conversational LLM** | Anthropic Conversational Model | Natural screener dialogue and optional Grandma Rose containment persona |
| **Structured Classifier** | Anthropic Fast Structured Classifier | Per-turn scam signal extraction with strict JSON schema & quote citation |
| **State & Ephemeral Store** | Redis | Per-call state machine, turn logs, deduplicated signals, and single-use TTL action tokens |
| **Frontend Dashboard** | Next.js (Authenticated SSE Dashboard) | Live call monitoring, evidence feed, risk gauges, and caregiver action controls |
| **Testing** | `pytest` | Unit, integration, state-machine, security, and adversarial prompt-injection tests |

---

## 3. Strict Repository Layout

All project artifacts must conform to the following directory and module structure:

```text
Scam-shield/
├── IDEA.md
├── docs/
│   ├── ARCHITECTURE.md          # System architecture, call lifecycle, sequence diagrams, trust boundaries
│   └── API.md                   # Twilio webhooks, WebSocket protocol, Dashboard REST & SSE schemas
├── backend/
│   └── app/
│       ├── __init__.py
│       ├── config.py            # Environment settings, Twilio/Anthropic/Redis config, risk constants
│       ├── security.py          # Twilio signature validation, dashboard auth, PII/OTP redaction, token crypto
│       ├── state_machine.py     # Deterministic per-call state, risk scoring, band transitions, Rose timer
│       ├── classifier.py        # Fast structured classifier, quote verification, stale turn_id rejection
│       ├── personas.py          # Screener & Grandma Rose system prompts and strict output guardrails
│       ├── ws_relay.py          # Twilio ConversationRelay WebSocket handler and turn orchestration
│       ├── twilio_webhooks.py   # Inbound voice TwiML webhook, status callbacks, inbound SMS command handler
│       ├── dashboard_api.py     # Authenticated SSE stream and single-use caregiver action endpoints
│       └── main.py              # FastAPI app entrypoint, router mounting, Redis lifecycle
├── dashboard/                   # Next.js authenticated caregiver dashboard (SSE client, call cards, controls)
└── tests/                       # pytest suite (state machine, classifier verification, webhooks, adversarial)
```

---

## 4. Non-Negotiable Deterministic Rules

These invariants are enforced in application code (`state_machine.py`, `classifier.py`, `security.py`, `twilio_webhooks.py`, `ws_relay.py`) and cannot be overridden by any LLM prompt or caller input:

### 4.1 Routing & Transfer Authority
1. **Zero LLM Routing Authority:** The conversational LLM and classifier **never** execute transfers, terminate calls, or change call destinations directly. They only produce text responses or structured signal proposals.
2. **Authenticated Single-Use Family Approval for Every Transfer:** Every call transfer to the senior requires an explicit, authenticated, single-use, short-lived caregiver approval token bound to the active `callSid`—**even if the caller's phone number is on an allowlist** (preventing caller-ID spoofing bypasses).
3. **Senior Isolation on High Risk:** Once a call enters the high-risk band (70–100), transfer to the senior is permanently blocked for that `callSid`, and the senior is never connected.

### 4.2 Signal Weights, Deduplication & Evidence Verification
Signals extracted by the fast structured classifier use fixed deterministic weights:

| Signal Type | Deterministic Weight |
| :--- | :---: |
| Authority impersonation (IRS, SSA, bank, police, tech support) | **25** |
| Family emergency (grandchild in jail, accident, kidnapping) | **25** |
| Gift cards / crypto / suspicious payment (wire, Zelle, Bitcoin ATM) | **30** |
| Urgency / threat (arrest warrant, account freeze, immediate deadline) | **15** |
| Secrecy ("don't tell anyone", "keep this between us") | **20** |
| Credentials / OTP (SSN, PIN, bank login, 2FA/OTP codes) | **25** |
| Remote access (AnyDesk, TeamViewer, screen share install) | **20** |

Additional scoring invariants:
- **Deduplicate Signal Types Across Turns:** Each signal category is counted at most once per `callSid`, even if triggered across multiple turns.
- **Cap Sum at 100:** Total risk score is clamped to `[0, 100]`.
- **Verbatim Quote Verification:** Every reported signal must include a `turn_id` and `quote`. Application code must verify that `quote` is an exact (case/whitespace-normalized) verbatim substring of the caller's transcript in the cited `turn_id`. Unverified signals are discarded.
- **Track `current_risk` vs. `peak_risk` Separately:** `current_risk` reflects the active evaluated risk state while `peak_risk` monotonically records the highest verified score reached during the call.
- **Reject Stale `turn_id`s:** Out-of-order or stale classifier results referencing superseded `turn_id`s are rejected so delayed async responses cannot corrupt state transitions.

### 4.3 Risk Bands & Escalation Actions

| Risk Band | Score Range | Deterministic System Behavior |
| :--- | :---: | :--- |
| **Low** | `0 – 39` | Continue screening / take message; caregiver may still approve transfer explicitly via single-use token. |
| **Medium** | `40 – 69` | Switch screener into **clarify** mode to probe caller claims; send **at most 1 `Review` SMS** per `callSid` to family. |
| **High** | `70 – 100` | Disconnect / block senior connection permanently for this `callSid`; send **at most 1 `Urgent` SMS** per `callSid`; optionally transition caller to **Grandma Rose** containment mode. |

### 4.4 Grandma Rose Containment & SMS Termination
- **Time-Bounded Rose Mode:** Optional Grandma Rose containment is strictly time-bounded with a **2-minute default** duration and a **10-minute hard maximum**. When the timer expires, application code forcibly terminates the Twilio call.
- **Safe SMS Termination Keyword:** Caregiver SMS call termination must use **`HANGUP <call-code>`** (bound to the active call's short code / `callSid`). Never use `END`, `STOP`, or `CANCEL`, as those are carrier/Twilio opt-out keywords that would unsubscribe the caregiver from future alerts.

### 4.5 Privacy & Data Protection
- **No Default Audio Recording:** Twilio call audio recording is **disabled by default**.
- **PII & OTP Redaction:** Transcripts, logs, Redis state, SMS alerts, and SSE dashboard payloads must pass through `security.py` redaction filters to mask sensitive PII and OTPs (SSNs, full payment card numbers, 4–8 digit verification codes, bank account numbers) before storage or display.

---

## 5. Build Milestones (1 through 4)

### Milestone 1: Dec 10 – Dec 17 — Core Voice Loop
- Provision dedicated Twilio number and configure ConversationRelay TwiML webhook (`POST /twilio/voice`) and status callback (`POST /twilio/status`).
- Implement `backend/app/config.py`, `main.py`, `twilio_webhooks.py`, `personas.py` (Screener persona), and `ws_relay.py`.
- Connect Twilio ConversationRelay WebSocket to Anthropic conversational model for low-latency real-time screening dialogue.
- Verify end-to-end inbound call → ConversationRelay WebSocket → spoken response loop with audio recording disabled.

### Milestone 2: Dec 18 – Dec 28 — Classifier & Deterministic State Machine
- Implement `backend/app/classifier.py` using Anthropic fast structured output for the 7 scam signal categories.
- Implement `backend/app/state_machine.py` backed by Redis per-call state:
  - Deterministic signal weights, cross-turn deduplication, 0–100 clamping.
  - Verbatim quote substring verification against stored caller turns and stale `turn_id` rejection.
  - Separate tracking of `current_risk` and `peak_risk`.
  - Risk band transitions (`0–39`, `40–69`, `70–100`) and single-SMS-per-band rate-limit flags.
- Implement `backend/app/security.py` for Twilio request signature validation, PII/OTP redaction, and single-use TTL token generation.

### Milestone 3: Dec 29 – Jan 5 — Family Alerts, Dashboard, Transfer & Rose Mode
- Implement Twilio Messaging outbound alerts (`Review` and `Urgent` SMS, max 1 each per `callSid`) and inbound SMS handler for `HANGUP <call-code>` and single-use transfer approvals.
- Implement `backend/app/dashboard_api.py` with authenticated SSE live stream and REST endpoints for call actions (approve transfer, hangup, toggle/stop Rose mode).
- Build `dashboard/` (Next.js authenticated SSE dashboard) displaying live redacted transcripts, quote-verified evidence badges, `current_risk` / `peak_risk` meters, and one-click single-use transfer/hangup controls.
- Implement **Grandma Rose** persona in `personas.py` and deterministic timer enforcement in `state_machine.py` / `ws_relay.py` (2-minute default, 10-minute hard max).

### Milestone 4: Jan 6 – Jan 15 — Adversarial Testing & Documentation Finalization
- Complete `tests/` with `pytest` covering:
  - Prompt-injection attempts trying to trick the LLM into transferring or hanging up.
  - Allowlisted-number caller-ID spoofing attempts (verifying single-use family approval is still required).
  - Unverified/hallucinated quotes and stale/out-of-order `turn_id` classifier responses.
  - SMS rate-limit enforcement (max 1 `Review`, max 1 `Urgent`), `HANGUP <call-code>` parsing, and Rose mode hard 10-minute cutoff.
  - PII/OTP redaction across transcripts, Redis, SMS, and SSE streams.
- Finalize `docs/ARCHITECTURE.md` and `docs/API.md` to match the implemented codebase and verify end-to-end hackathon demo readiness.
