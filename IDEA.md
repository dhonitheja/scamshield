# ScamShield v2.0 — Project Specification (Twilio Voice AI Hackathon Track 1)

> **Revised Dec 18, 2026** from the "ScamShield 2.0 — Twilio Voice AI Hackathon Spec" docx. Sections 6–11 are new and describe planned work, not built behavior. Where they conflict with sections 1–5, sections 6–11 win (Grandma Rose is demoted to a plain containment agent).

## 0. Positioning

Phones now screen calls before they ring (Apple, Google, Truecaller), and O2's "Daisy" already owns the AI-granny scam-baiter. Plain screening plus SMS no longer reads as new. **ScamShield 2.0 protects the conversation after it connects**: approved calls stay in a Twilio Conference so ScamShield keeps listening and can whisper to the senior. It builds on the existing core (repo `dhonitheja/scamshield` v0.2.0, Track 1).

| Feature | Decision |
| :--- | :--- |
| Existing core: deterministic scorer, quote-verified evidence, PII masking, approval tokens, 213 tests | Keep, reuse as-is |
| Guardian Whisper (in-ear coaching on bridged calls, DTMF 9 takeover) | **Build** (headline) |
| Kinship handshake (out-of-band SMS check + keypad safe word + liveness phrase) | **Build** |
| STIR/SHAKEN + Lookup line-type signals | **Build** (~1 day) |
| Twilio Agent Connect migration | Build only if under 3 days |
| Judge sandbox (judge plays the senior) | **Build** |
| Scam-Scout outbound (dial suspicious callback numbers) | Stretch, only if ahead by Jan 7, mock scam number only |
| Acoustic deepfake detection, Conversation Intelligence evidence pack | Cut, future work |
| Grandma Rose scam-baiter | Demote to a plain containment agent |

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

---

## 6. Guardian Whisper (new, planned)

Once a call is approved, ScamShield stays on it as a silent coach that only the senior can hear, and speaks up if the caller pivots to a scam.

- Approved calls bridge into a **Twilio Conference** instead of a cold transfer. Room names are opaque UUIDs, never names or numbers.
- After the senior's participant-join event, ScamShield adds an AI leg as a coach targeting only the senior's call, so the caller cannot hear it.
- The existing scorer keeps running on the bridged transcript. A pivot signal triggers **one** short whisper; the call is never cut automatically.
- The senior presses **9** to leave. The caller is handed to the containment agent and the family gets an urgent SMS.

| Trigger | Whisper (under 12 words) |
| :--- | :--- |
| Remote access app (AnyDesk, TeamViewer) | "Pause. Banks never ask you to install apps. Press 9." |
| One-time code or PIN | "Don't read that code to anyone. Press 9 if unsure." |
| Gift cards, wire, crypto | "That payment is a scam sign. Press 9 and I'll help." |
| Secrecy ("don't tell anyone") | "Real callers don't ask for secrets. Press 9." |
| Urgent threat (arrest, frozen account) | "Take your time. You can hang up and call back." |

**Containment agent (replaces Grandma Rose):** polite, neutral, says the senior is unavailable, takes no message, ends the call within **60 seconds**. No persona, no baiting.

**Open question, day 1:** how the coach leg gets audio in. It must be a call leg into the conference that is itself connected to ConversationRelay. Prove this before building on it. If it does not work by **Dec 24**, fall back to a hosted judge demo where the Guardian runs as a second, clearly labelled leg, and say so in the write-up.

## 7. Kinship Handshake (new, planned)

When a caller claims to be family, ScamShield checks with the real relative by SMS while the call is still going, so a cloned voice alone is not enough.

- **Trigger:** the caller claims a family relationship, or risk reaches 40+ with a family-emergency signal.
- **SMS to the registered relative:** "Are you calling Grandma right now? Reply YES or IMPOSTOR."
- **Keypad safe word, in parallel:** the family sets a numeric safe word (6+ digits) in the dashboard; Redis stores only a salted hash. The caller types it on the keypad and plain Python checks the hash, so Claude never sees the digits and they never reach logs or transcripts. Two tries.
- **Liveness prompt (Review band, 40–69):** the screener asks the caller to repeat a fresh phrase such as "Please say: blue seven river", words picked per call with Python's `secrets` module. A wrong or very delayed answer adds risk.
- YES plus a correct answer lowers risk; IMPOSTOR, a wrong answer, or no reply in 45 s raises it. No SMS reply is treated as *unverified*, not as impostor proof.
- Replies use an inbound SMS webhook and reuse the existing replay-protected token checks. Challenge answers stay hashed in Redis and never go to the LLM or logs.

### Quantum Evidence Vault (proposed, after Guardian Whisper)

Guardian Whisper remains the primary deliverable. Complete the live conference test or document the fallback before enabling the vault for real incidents. Kinship verification remains independent. A valid evidence signature cannot verify a caller or authorize a transfer.

The [Quantum Evidence Vault requirements](docs/requirements/functional/FR-020-quantum-evidence-vault.md) specify a redacted incident record, a SHA-256 event chain and two required signatures, Ed25519 and ML-DSA-65. A background worker seals the record after the call. The demo uses synthetic evidence and real verification. No quantum hardware is needed.

## 8. Risk Scoring Additions (new, planned)

New signals are fixed weights in the existing deterministic scorer. The model still never decides on its own. Weights are starting points to tune against test calls.

| Signal | Source | Weight |
| :--- | :--- | :---: |
| STIR/SHAKEN failed or missing attestation | `StirVerstat` on the incoming webhook | +15 |
| Non-fixed VoIP line | Lookup line type intelligence | +10 |
| Caller name mismatch with claimed identity | Lookup caller name | +10 |
| Relative replied IMPOSTOR | Kinship SMS | +50 |
| Family challenge failed or unanswered | Screener | +25 |
| Relative replied YES and challenge passed | Kinship SMS + screener | −40 |
| In-call pivot (remote access, code, payment, secrecy) | Scorer on bridged transcript | whisper, no score change |

Telephony signals never block alone; legitimate callers on VoIP or without attestation are common.

## 9. Judge Sandbox & Demo Video (new, planned)

**Sandbox:** the judge plays the senior. They open the demo page (no login), enter their own number, pick a scenario (fake bank fraud desk, tech-support AnyDesk trap, "grandson in trouble"), and ScamShield bridges a scripted AI scammer to them inside a conference with the Guardian attached. The scammer starts friendly then pivots; the judge hears the whisper and can press 9, then gets the family-style SMS summary.
Guardrails: one call per number per hour, 3-minute cap, plain dial-in number as fallback, outbound calls only to allowlisted numbers.

**Video (under 3 minutes):**

| Time | Content |
| :--- | :--- |
| 0:00–0:15 | Live: a "bank" caller asks the senior to install AnyDesk; whisper plays, screen shows "caller can't hear this" |
| 0:15–0:45 | Senior presses 9; containment agent takes over; family's phone buzzes |
| 0:45–1:15 | The problem: phones screen before ringing, nothing protects the call after it connects. One verified loss statistic |
| 1:15–1:45 | Kinship handshake: cloned "grandson" call, relative replies IMPOSTOR, risk jumps |
| 1:45–2:30 | Architecture diagram and security story (deterministic core, verified quotes, PII masking, tests) |
| 2:30–2:50 | How judges try the sandbox |

## 10. Error Handling & Guardrails (new)

The call must never go silent or leave the senior alone with a live scam because of a ScamShield fault.

| Situation | Behaviour |
| :--- | :--- |
| Coach leg fails to join | Call continues normally; dashboard and family SMS still work |
| Whisper fires during senior's speech | Queue until the senior stops, unless it is a code or payment trigger |
| Scorer or LLM timeout | Fall back to keyword triggers; never block the call |
| Kinship SMS gets no reply | Treat as unverified, not impostor proof |
| DTMF 9 pressed by accident | Containment agent stays polite and neutral; the senior can call back |
| Caller hangs up | Close the conference, send the summary |

Also: the model never transfers, hangs up or picks destinations (keep the approval tokens); no recording; PII masked before the LLM and logs. **Close the redaction gaps listed in CHANGELOG first** (spoken digits like "double five", slash-separated numbers) before adding channels.

## 11. Hackathon Requirements & Submission

Deadline **Jan 25, 2027, 5:00 PM PT**; aim to submit **Jan 23**. Judging: technological implementation, design (natural call and error handling), potential impact, innovation, presentation.

- [ ] Working voice agent on ConversationRelay (Agent Connect, Media Streams or SIP Trunking also qualify), Track 1
- [ ] Text description: what it does, who it's for, how it uses Twilio
- [ ] Public repo with an open-source license visible on the repo page
- [ ] Demo video under 3 minutes, public on YouTube, live call in the first 10–15 seconds
- [ ] Phone number or hosted trigger judges can use, plus credentials if the dashboard is gated
- [ ] Optional architecture write-up
- [ ] "Major updates built during the hackathon" section listing everything added after Dec 1 (confirm the pre-existing-code rule in the Official Rules)
- [ ] README: one-line pitch, sandbox link, dial-in number, 3 scenarios, one-command setup
- [ ] Persistent TLS host (no ngrok), spend caps on Twilio and Anthropic, line kept up through Feb 19, 2027
- [ ] Test number and sandbox from 3 phones and 2 carriers the day before
- [ ] No real personal numbers or PII in the video

**Verify at the original source before using in the video or write-up** (the research report's citations did not line up with its claims): FBI IC3 2025 losses incl. age 60+; FTC 2025 fraud losses; registered participant count; pre-existing-code rule; Twilio prices (ConversationRelay, Lookup, Media Streams); Agent Connect package/FastAPI support; Conference coach behaviour and error codes 16027/16028; competitor features (iOS Call Screening, Pixel Scam Detection, Truecaller Family Protection).
