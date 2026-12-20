# Changelog

All notable changes to ScamShield are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may include behavior changes).

## [Unreleased]

### Added
- Fallback B (ADR-020 amendment): optional senior safety text on a cold transfer (`SENIOR_TRANSFER_SMS=1`, fixed line by band) and a dashboard **Contain** button (`POST /api/calls/{sid}/contain`, single-use action-bound token) that runs the press-9 path for a bridged call. `senior_digit` now shares `contain_bridged`; log event renamed `senior_escalated` → `call_contained by=senior|caregiver`. `tests/test_fallback_b.py`.
- Caller-name signal (FR-016.4, ADR-021 amendment; needs `LOOKUP_ENABLED=1`): an explicit self-introduction ("my name is X", "this is X calling") triggers one Lookup Caller Name request per US call; a CNAM personal name sharing no word with the claim adds +10 (`name_mismatch`). No data, business names and errors add 0; only name-word digests are cached.
- Guardian Whisper bridge (ADR-027, FR-019; off unless `WHISPER_BRIDGE=1`, not proven live): approved calls join an opaque-UUID Conference; signed `/twilio/conference` dials the senior on the caller's join and adds a coaching leg (`COACH_SIP_URI`) on the senior's join, each once; `/twilio/whisper` + `/ws/whisper` play only fixed whisper templates from grounded classifier categories; keypad 9 on the coach leg runs `senior_digit`; coach failure leaves the call running, an unanswered senior returns the caller to screening. `tests/test_whisper_bridge.py`.
- Independent review fixes: rate limiter keys on the real client behind a proxy (`FORWARDED_ALLOW_IPS`) and fails open when its table is full (ADR-024 amendment); a late kinship reply or keypad deadline no longer rewrites APPROVED_TRANSFER (press 9 and the bridged-call detach keep working, no second approval); safe-word tries reserved before hashing; comma-grouped codes redacted unless a currency marker is adjacent; sandbox checks proof of work before the allowlist; README containment timing and press-9 wording corrected.
- Phase 8 release readiness: MIT `LICENSE`; README rewritten for 2.0 (pitch, sandbox and dial-in placeholders, 3 scenarios, diagram, "Major updates built during the hackathon"); one-command stack `docker compose up --build` (new `dashboard/Dockerfile`, backend and dashboard services on loopback); `docs/DEPLOY.md` (persistent TLS host, Caddy example, Anthropic spend limit and Twilio usage triggers); `docs/RELEASE-CHECKLIST.md`; `docs/ARCHITECTURE.md` updated for the containment agent and 2.0 additions.
- Phase 7 decision (ADR-026): Twilio Agent Connect migration deferred; the relay loop stays the safety boundary and Conversation Memory would add an unredacted, non-expiring store of caller content. Revisit criteria recorded.
- Phase 6 judge sandbox (ADR-025, FR-018; off unless `SANDBOX_ENABLED=1`): `/demo` page, proof-of-work `/sandbox/call` to operator-allowlisted numbers only (1 per number per hour, hourly cap), scripted scammer on `/ws/sandbox` with labelled Guardian warnings, press 9 to end, 180 s limit, summary SMS. `tests/test_sandbox.py`.
- Rate limiting (ADR-024): per-client fixed window on `/twilio/` (300/min), `/api/` (120/min) and `/ws/` (60/min, handshake refused with 1008); HTTP over the limit gets 429 + `Retry-After`. Health probes exempt. `tests/test_rate_limit.py`.
- Phase 5 (ADR-023, FR-017): liveness phrase on the first Review reply (3 fresh words via `secrets`; wrong or late answer +25, scored in code before the reply); dashboard form to set the family safe word (digits cleared, never kept in state). Tests: `tests/test_liveness.py`, 2 dashboard tests.
- Phase 4 press-9 handler (ADR-022): `senior_digit` / `CallStateMachine.escalate` move a bridged call to permanent containment, re-bridge the caller to the relay (dropping the senior) and send an urgent family SMS. Other digits, a 9 before the bridge and a repeated 9 are ignored. Not yet wired to a digit source.
- Phase 4 (ADR-022, partial): deterministic Guardian Whisper policy (`backend/app/whisper.py`: fixed templates under 12 words, priority, 30 s cooldown, queue while the senior speaks except code and payment). Bridge, press-9 and whisper delivery are not built yet.
- Phase 3 (ADR-021, FR-016): Lookup line type now runs with a 3 s timeout and a 1 h per-number cache (hashed key; failures not cached); tests for every `StirVerstat` value, missing parameter, Lookup timeout/error and cache hit (`tests/test_telephony_signals.py`). Caller-name signal deferred (US-only, paid, needs a comparison target).
- Phase 2 spike (ADR-020, off unless `COACH_SPIKE=1`): `/twilio/coach` and `/ws/coach` ConversationRelay coach leg that whispers one fixed line and logs only what it hears by count; `scripts/spike_coach_leg.py` (dry run by default). Live proof pending.
- Phase 1 hardening (ADR-019): `redact()` now masks "double five", "triple zero", "oh", tens/teens words ("twenty one"), slash-, dot- and comma-separated runs and zero-width separators when a run stands for 4+ digits (comma-thousands amounts like `$4,500,000` stay readable). Table-driven tests in `tests/test_redaction.py`.
- Dashboard `npm run lint` (ESLint, `eslint-config-next`) and `npm run typecheck` (`tsc --noEmit`, `checkJs`); CI runs both, plus `bandit` and a gitleaks secret scan.
- Kinship handshake: a family-emergency signal texts the caregiver `YES <code>` / `IMPOSTOR <code>` (call-bound, single use) and, if a safe word is set, asks the caller to key it on the keypad (`dtmf`, `#` to submit, 2 tries, 45 s timeout). IMPOSTOR +50, failed or unanswered challenge +25, YES plus a correct safe word -40; no SMS reply is unverified, not impostor. A safe word never lowers a peak of 70+.
- `PUT /api/safeword` (6-12 digits). Only a salted PBKDF2 hash is stored; the digits never reach the LLM, logs, transcript or SSE.
- Telephony signals: failed or missing STIR/SHAKEN attestation +15 (forwarded from `StirVerstat` as a relay custom parameter); non-fixed VoIP +10 when `LOOKUP_ENABLED=1`. They only add to the score.
- `CallStateMachine.adjust`, a signed score adjustment that revokes a pending approval when risk rises.
- Tests: `tests/test_kinship_telephony.py` (10).

### Changed
- Fix (FR-017.1): a Review-band call that the Review SMS had moved to AWAITING_APPROVAL fell through to the open Claude screener, so the liveness phrase could be skipped and `CLARIFY` stopped. `ws_relay.in_review` now treats AWAITING_APPROVAL at risk 40+ as Review; a low-risk call awaiting dashboard approval keeps the screener. Tests in `tests/test_liveness.py`.
- Fix: `/twilio/voice` now sets `dtmfDetection="true"` on ConversationRelay; without it the keypad safe-word challenge received no digits in live calls.
- Grandma Rose retired: containment now uses a neutral automated-assistant prompt (no persona, no baiting) and a 60 s hard cap (was 120 s default, 600 s max). Dashboard says "containment agent".
- The containment line is now a neutral "person unavailable" goodbye with no message offer (Rose demotion, IDEA.md section 6).

- CI `audit` job: `pip-audit` on the pinned `constraints.txt` and `npm audit --omit=dev --audit-level=high` for the dashboard.
- Dependabot weekly update PRs for pip, npm and GitHub Actions.
- Backend `Dockerfile` (Python 3.13 slim, non-root, `PORT` env, `HEALTHCHECK` on `/readyz`) and a CI job that builds it.
- Redaction masks runs of 4+ spoken or comma-separated digits ("four one one one", "4, 1, 1, 1") before storage, logs, SMS and SSE (NFR-002.7).
- Tests for previously untested refusal paths: Rose cumulative 600 s budget and invalid durations (FR-011.6), approval TTL bounds 1-300 s (FR-007.2), malformed ConversationRelay frames close with 1008 (FR-002).

### Fixed
- SMS commands copied with the alert's trailing period (`HANGUP C159A1DC22.`, `APPROVE <code> <token>.`) were silently ignored, so a caregiver's hangup did nothing. Trailing sentence punctuation is now stripped.
- A caller speaking at the moment a failed transfer was reverted could drop the call (1008): the relay re-read state after `begin_turn` refused the turn. `begin_turn` now raises `TransferInFlight` from inside its own transaction.

### Changed
- The greeting now says the caller is talking to an automated call assistant (AI disclosure).
- One process-wide Anthropic client serves the screener and the classifier, reusing pooled connections instead of a new TLS handshake per call.

## [0.2.0] - 2026-12-13

First tagged release. Hardening milestone.

### Added

- Dashboard tests: vitest, jsdom and @testing-library/react (`cd dashboard; npm test`, run in CI). 8 tests cover the
  caregiver actions and the Next.js config (FR-013, PLAN-010).
- `compose.yaml` (Redis 7.4, loopback, no persistence), `constraints.txt` (pinned versions; install with
  `-c constraints.txt`; verified on Linux Python 3.11 in Docker, 189 passed) and `README.md` quickstart.
- Dashboard events for REST actions: the transfer token request publishes AWAITING_APPROVAL, and `transfer_call`
  publishes APPROVED_TRANSFER after a successful update or the reverted state after a failure (FR-012).
- High-risk auto-disconnect (FR-015): a call in CONTAINMENT is ended after `DISCONNECT_DELAY_SECONDS`
  (default 45, valid 5-300) unless Rose mode is active. The dashboard shows a notice beside the Rose control (CS-009).
- `POST /twilio/status` reconciles call state on a terminal `CallStatus`. Exactly one closing event is published,
  and unknown call SIDs create no state (FR-014).
- `GET /healthz` and `GET /readyz` (Redis PING within 1 s; 503 `redis_unreachable` otherwise), and JSON logs without
  PII that identify calls by `call_ref` (NFR-006).
- Ruff, mypy, an 80% coverage gate and GitHub Actions CI (Python 3.11 and 3.13, plus the dashboard build),
  `requirements-dev.txt` and `.env.example` (NFR-007).
- New env var `CALL_STATE_TTL_SECONDS` (default 86400, must be greater than 600).

### Changed

- Twilio REST calls are bounded (4 s timeout, 0.5 s backoff). Hangup and relay `end_call` make 2 attempts and transfer
  makes 1. Errors are logged by class and `http_status` only, and a failed alert send releases the alert claim (NFR-003).
- One shared Redis client, a TTL on every state write, and WATCH retries capped at 10 jittered attempts, after which
  `StateContention` is raised: dashboard 503 with `Retry-After`, `/twilio/sms` empty TwiML, relay close 1011, and
  hangup is still sent (NFR-004).
- Relay caps: prompt pre-sliced to 2000 chars, 1000 chars after redaction, 20 caller turns and 40 history messages.
- An unconfigured SMS channel returns 403.
- Invalid `DISCONNECT_DELAY_SECONDS` or `CALL_STATE_TTL_SECONDS` fails at import.
- A Twilio failure on dashboard transfer/hangup returns 502. After a failed transfer the call reverts to
  SCREENING/REVIEW (`cancel_transfer`) and the caregiver can issue a new approval; the used credential stays consumed.
- While a transfer is in flight the relay skips final caller prompts for up to `TRANSFER_GRACE_SECONDS` (10) instead of
  closing with 1008, so Twilio can swap in the `<Dial>`.
- Dashboard shows status-specific text for 502 (transfer vs hangup) and 503.
- `uvicorn --env-file .env` is the documented way to load `.env.example` values.
- `requirements.txt` is runtime-only; pytest and fakeredis moved to `requirements-dev.txt`.
- One-time `ruff format` pass; no behavior change.

### Fixed

- A failed transfer left the call in APPROVED_TRANSFER, so the next caller prompt dropped it (PLAN-004 Ambiguity 2).
- Dashboard live updates: Next.js gzip buffered the proxied SSE stream (`compress: false`).
- Digit groups split by double spaces, tabs or newlines bypassed redaction and could reach SMS, the dashboard and the
  classifier (NFR-002.8).

### Security

- Caller turns are redacted once at ingress, before the classifier (NFR-002.6, ADR-015).
- 17 adversarial tests: real-SDK injection path, expired and other-call HANGUP codes, and SMS PII across 9 formats.
- `.gitignore` now ignores `.env`.

### Known gaps

- ~~Comma/slash-separated digits, spoken-word numbers and zero-width separators still bypass `redact()`.~~ Closed by ADR-019.
- A HANGUP code for an already-closed call still sends a Twilio hangup to that call's own SID.
- SMS evidence can quote up to 120 chars of caller text.
- uvicorn access logs are plaintext; run with `--no-access-log`.
- Metrics are deferred (ADR-017).
- CI uses fakeredis, not a real Redis.
- The dashboard has tests but no lint.
- A read timeout after Twilio already applied the `<Dial>` can let a quick caregiver retry dial the senior twice (W-2).
- Caller speech during the transfer window is not assessed or transcribed (W-4).
- The backend suite against a real Redis is not in CI (the test harness's TestClient cancels the relay task on context exit).
- No Python dependency audit (pip-audit) in CI yet.

### Migration

- Set `CALL_STATE_TTL_SECONDS` and `DISCONNECT_DELAY_SECONDS` within their ranges, or leave them unset.
- Point the phone number's "Call status changes" webhook (or `StatusCallback`) at
  `https://<PUBLIC_BASE_URL>/twilio/status`. The service does not configure this (see `docs/API.md`).
- Dashboard and API clients should handle 503 with `Retry-After`.
- Configure `TWILIO_ACCOUNT_SID`, `TWILIO_PHONE_NUMBER` and `CAREGIVER_PHONE_NUMBER`, or `/twilio/sms` returns 403.
- Install development dependencies from `requirements-dev.txt`.
