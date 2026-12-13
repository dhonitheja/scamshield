---
id: "NFR-003"
title: "Resilience: bounded timeouts with fail-closed fallback"
type: "nonfunctional"
category: "reliability"
focus_track: "quality"
priority: "P0"
status: "accepted"
implementation_status: "implemented"
version: "1.3"
created: "2026-12-11"
author: "requirement-author-agent"
reviewer: "requirement-reviewer-agent"
source_files: ["backend/app/ws_relay.py", "backend/app/classifier.py", "backend/app/twilio_webhooks.py"]
test_files: ["tests/test_ws_relay.py", "tests/test_classifier.py", "tests/test_rose_mode.py", "tests/test_disconnect.py", "tests/test_twilio_failures.py", "tests/test_resource_bounds.py", "tests/test_state_machine.py::test_release_alert_reclaims_and_skips_closed_calls"]
verification_method: "test"
---

# NFR-003: Resilience (ISO/IEC 25010 reliability)

## Requirements (implemented)
1. The relay SHALL close with 1008 if no setup message arrives within 15 s (`ws_relay.py:24,145-147`).
2. On caller silence the relay SHALL send one reprompt after 15 s, then `{"type":"end"}` (`ws_relay.py:157-245`).
3. Reply generation SHALL be bounded to 12 s (`ws_relay.py:25,72,109`) with `max_retries=0` and `max_tokens=120` (`ws_relay.py:37,40`).
4. The classifier call SHALL be bounded to 8 s with `max_retries=0` (`classifier.py:79`); on timeout or invalid output the reply SHALL fall back to the fixed FALLBACK line.
5. The relay SHALL poll for supersession, closure and Rose deadline every 0.25 s (`ws_relay.py:26`).

6. Twilio REST failures SHALL be handled without an unhandled 500 (ADR-014, PLAN-004). All REST calls go through one wrapper `twilio_call` (`twilio_webhooks.py`); the SDK client carries a hard HTTP timeout (`TWILIO_TIMEOUT_SECONDS = 4`, a constant, not env). Every failure becomes a typed `TwilioCallError` with a class-only log line (`event=twilio_error`: op, attempt, error class, HTTP status; never SID, number, body or message). Terminal end/hangup gets 2 attempts and the state is closed first and stays closed on failure (fail-closed). Transfer gets 1 attempt (a retry could dial twice) and its credential stays consumed: dashboard returns 502, `/twilio/sms` returns empty TwiML. A failed transfer reverts the state with `cancel_transfer` from `APPROVED_TRANSFER` to the risk-derived SCREENING/REVIEW (PLAN-010), so screening resumes and the caregiver can issue a new approval; the used credential stays consumed. While a transfer is in flight the relay skips final caller prompts for up to `TRANSFER_GRACE_SECONDS=10` (FR-002.3 AC-4). Known gap (W-2): a read timeout after Twilio applied the `<Dial>` can let a quick retry dial the senior twice. A failed dashboard hangup returns 502 with the state closed. A missing `SENIOR_PHONE_NUMBER` on the dashboard transfer still returns 500 (out of scope, ADR-016 run). Tests: `tests/test_twilio_failures.py`.
7. An SMS alert SHALL NOT be lost when the send fails before Twilio accepts it: `notify_risk` calls `CallStateMachine.release_alert(sid, band)` (a no-op on a closed call) and re-raises, so a later assessed turn re-sends. A duplicate SMS after an ambiguous timeout is an accepted risk (ADR-014). The separate close-before-claim race is fixed (PLAN-001): alert tasks are awaited before `close_message`, bounded by `ALERT_WAIT_SECONDS=5`. Tests: `tests/test_twilio_failures.py`, `tests/test_state_machine.py::test_release_alert_reclaims_and_skips_closed_calls`.
8. Call-state contention SHALL fail safe (ADR-016, PLAN-005, NFR-004.8): after 10 lost WATCH attempts `StateContention` is raised with nothing committed. The relay closes 1011 (no transfer, no hang), `assess` falls back to FALLBACK, transfer and approval are refused, hangup still ends the call, and `/twilio/status` returns 500. Tests: `tests/test_resource_bounds.py`.

## Known gaps
- A Review or Urgent SMS whose send failed is lost if the caller goes silent (or the disconnect fires) before another assessed turn, because release only helps a later turn.
- A send still in flight when the call closes (abandoned after `ALERT_WAIT_SECONDS`) that then fails finds the call closed, so `release_alert` is a no-op and no retry is possible.
