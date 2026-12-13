---
id: "PLAN-010"
title: "Transfer failure recovery, transfer-window relay skip, dashboard sync and tests (as-built)"
type: "implementation-plan"
status: "implemented"
tier: "standard"
version: "1.0"
created: "2026-12-13"
author: "requirements-sync-agent"
change_request: "Resolve PLAN-004 Ambiguity 2 (failed transfer left APPROVED_TRANSFER and dropped the call on the next prompt); fix dashboard live updates; add dashboard tests and reproducible local/CI environment. Written after the fact from the shipped diff."
addresses_fr: ["FR-002", "FR-007", "FR-010", "FR-012", "FR-013"]
addresses_nfr: ["NFR-003", "NFR-007", "NFR-008"]
addresses_us: ["US-010", "US-012", "US-013"]
constrained_by_adrs: ["ADR-014", "ADR-018"]
proposes_new_adrs: []
proposes_new_requirements: []
supersedes: ""
superseded_by: ""
---

# PLAN-010: Transfer failure recovery and dashboard sync (as-built)

## Summary
Five changes, all within existing requirements and ADRs (no new FR/US/ADR).

1. **Transfer failure recovery.** `CallStateMachine.cancel_transfer` reverts APPROVED_TRANSFER to `risk_state()` (SCREENING/REVIEW). `transfer_call` calls it and publishes the result when `twilio_call` raises `TwilioCallError`, then re-raises (dashboard 502, `/twilio/sms` empty TwiML unchanged). The used credential stays consumed and the update is still a single attempt (ADR-014 unchanged); the caregiver may issue a new approval and retry. Resolves PLAN-004 Ambiguity 2.
2. **Relay transfer window.** In `ws_relay.relay`, `begin_turn` raising `ValueError` while the persisted state is APPROVED_TRANSFER skips the prompt (reply cancelled and reset, no error) so Twilio can swap in the `<Dial>`. `TRANSFER_GRACE_SECONDS = 10` (above the 4 s REST timeout) bounds it; after that the old 1008 close applies.
3. **Dashboard sync.** `/api/calls/{sid}/token` (transfer) publishes AWAITING_APPROVAL. `transfer_call` publishes APPROVED_TRANSFER after a successful update (publish `RedisError` suppressed) or the reverted state after a failure.
4. **Dashboard fixes and tests.** `compress: false` in `next.config.mjs` (gzip buffered the proxied SSE stream, found live and A/B verified). `page.js` shows 502 text per action (transfer vs hangup) and 503 text. New vitest + jsdom + @testing-library/react suite (`npm test`, in CI): `caregiver-actions.test.jsx` (7) and `next-config.test.js` (1).
5. **Environment.** `compose.yaml` (Redis 7.4, loopback, no persistence), `constraints.txt` (`pip install -r requirements-dev.txt -c constraints.txt`, used in CI), `README.md` quickstart, `uvicorn --env-file .env` (`.env.example` header).

**Security-Impact: low.** No new authority path: the credential is not restored, the revert happens only after a failed single attempt, and the transfer-window skip only suppresses replies for at most 10 s (the screener has no transfer power). Publishes carry the same redacted snapshot as before.

## Requirements Addressed
| Req ID | Change |
|--------|--------|
| FR-007.3 | `cancel_transfer` (AC-4) |
| FR-010.5 | revert after failed transfer (AC-2), success publish (AC-3) |
| FR-002.3 | transfer-window skip (AC-4) |
| FR-012.4 | token and transfer publishes (AC-4) |
| FR-013.4, FR-013.5 | status-specific errors (AC-3), compression off (AC-3), dashboard tests |
| NFR-003.6, NFR-007, NFR-008 | revert text, 189 + 8 tests, 3.11 verified in Docker |

## ADR Guardrails
| ADR | How respected |
|-----|---------------|
| ADR-014 | One transfer attempt, credential stays consumed, 502/empty TwiML unchanged. Only the post-failure state changes (accepted default updated, v1.1). |
| ADR-018 | `npm test` added to CI beside the build; constraints used in CI install. |

## Source File Changes
- `backend/app/state_machine.py`: `cancel_transfer`.
- `backend/app/twilio_webhooks.py`: `transfer_call` revert and publish.
- `backend/app/dashboard_api.py`: publish after transfer token issue.
- `backend/app/ws_relay.py`: `TRANSFER_GRACE_SECONDS`, `transfer_since`, skip branch.
- `dashboard/app/page.js`, `dashboard/next.config.mjs`, `dashboard/package.json`, `dashboard/vitest.config.mjs`, `dashboard/tests/*`.
- `.github/workflows/ci.yml`, `.env.example`, `compose.yaml`, `constraints.txt`, `README.md`.

## Tests
Backend 189 passing (97.23% coverage): `tests/test_twilio_failures.py::test_dashboard_transfer_failure_resumes_screening_and_retry_succeeds`; `tests/test_ws_relay.py::test_caller_turn_during_transfer_keeps_session_open`, `::test_caller_turn_during_transfer_with_reply_in_flight`, `::test_stuck_transfer_ends_session_after_grace`. Dashboard 8 passing. The suite also passed on Linux Python 3.11 in Docker with `constraints.txt`.

## Risk Assessment
- **W-2.** A read timeout after Twilio already applied the `<Dial>` is reported as failure and reverted, so a quick caregiver retry can dial the senior twice. Accepted: retry is a manual caregiver action; the single-attempt rule (no automatic retry) stays.
- **W-4.** Caller speech during the transfer window is not assessed or transcribed.
- **Real Redis not in CI.** The backend suite uses fakeredis; the harness's TestClient cancels the relay task on context exit.
- A missing `SENIOR_PHONE_NUMBER` on dashboard transfer still returns 500 (PLAN-004 Ambiguity 3, unchanged).

## New Requirements (if any)
None.

## As-built (Requirements Sync)
- Docs updated: ADR-014 v1.1, FR-002 v1.1, FR-007 v1.1, FR-010 v1.2, FR-012 v1.1, FR-013 v1.2, NFR-003 v1.3, NFR-007 v1.4, NFR-008 v1.3, US-013 v1.1, CS-009, PLAN-004 (Ambiguity 2 resolved), API.md, ARCHITECTURE.md, CLAUDE.md, CHANGELOG.md [0.2.0], traceability matrix.
- `sdlc-metadata.yml` is written by the orchestrator, not this sync.
